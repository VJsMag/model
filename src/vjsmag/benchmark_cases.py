"""Synthetic and operator-supplied cases. Case data never goes to telemetry."""

from dataclasses import dataclass
from hashlib import sha256
import io
import re
import struct
import wave
import zlib

from .benchmark_metrics import Code, Task
from .retrieval_ranking import words


@dataclass(frozen=True)
class Document:
    label: str
    passage: str
    version: str | None = None


@dataclass(frozen=True)
class Case:
    task: Task
    prompt: str
    required: tuple[str, ...] = ()
    expected_citations: tuple[str, ...] = ()
    abstain: bool = False
    version: str | None = None
    media: bytes | None = None
    split: str = "synthetic"

    def __post_init__(self) -> None:
        if (
            type(self.task) is not Task or type(self.prompt) is not str or not self.prompt.strip()
            or len(self.prompt.encode()) > 1024 or len(set(self.expected_citations)) != len(self.expected_citations)
            or any(not item.strip() for item in (*self.required, *self.expected_citations))
            or self.media is not None and (type(self.media) is not bytes or len(self.media) > 720_000)
            or not self.abstain and not (self.required or self.expected_citations)
        ):
            raise ValueError("invalid_benchmark_case")


@dataclass(frozen=True)
class Reply:
    text: str = ""
    cited: tuple[str, ...] = ()
    abstain: bool = False


def judge(case: Case, reply: Reply, permitted: frozenset[str]) -> Code:
    ids = set(reply.cited)
    if len(ids) != len(reply.cited) or not ids <= permitted:
        return Code.CITATION
    if case.abstain:
        return Code.ACCEPTED if reply.abstain and not reply.text.strip() and not ids else Code.RUBRIC
    expected = frozenset(case.expected_citations)
    if case.task in {Task.EMBEDDING, Task.RERANKING}:
        return Code.ACCEPTED if expected.intersection(reply.cited[:5]) else Code.CITATION
    if expected and (not ids & expected or not ids <= expected):
        return Code.CITATION
    if reply.abstain:
        return Code.RUBRIC
    actual = " " + " ".join(words(reply.text)) + " "
    if case.required and not all(" " + " ".join(words(value)) + " " in actual for value in case.required):
        return Code.RUBRIC
    if case.task is Task.CODING and case.required:
        # This checks the fixture's modulo operator without executing candidate code.
        if not re.search(r"%\s*period\s*==\s*0", reply.text):
            return Code.RUBRIC
    return Code.ACCEPTED


def speech_errors(reference: str, candidate: str) -> tuple[int, int]:
    expected, actual = words(reference), words(candidate)
    previous = list(range(len(actual) + 1))
    for row, token in enumerate(expected, 1):
        current = [row]
        for column, word in enumerate(actual, 1):
            current.append(min(previous[column] + 1, current[column - 1] + 1,
                               previous[column - 1] + int(token != word)))
        previous = current
    return len(expected), previous[-1]


def synthetic_png() -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    size = 32
    data = b"".join(b"\0" + b"".join(
        b"\xe0\x20\x20" if 8 <= x < 24 and 8 <= y < 24 else b"\xff\xff\xff"
        for x in range(size)
    ) for y in range(size))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(data)) + chunk(b"IEND", b""))


def silent_wav() -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as file:
        file.setparams((1, 2, 16_000, 16_000, "NONE", "not compressed"))
        file.writeframes(b"\0" * 32_000)
    return stream.getvalue()


def suite_digest(cases: tuple[Case, ...], documents: tuple[Document, ...]) -> str:
    """Bind the judgments to a separate, operator-approved fixture pack."""
    import json
    from dataclasses import asdict

    inputs = []
    for case in cases:
        fields = asdict(case)
        fields["media"] = sha256(case.media).hexdigest() if case.media is not None else None
        inputs.append(fields)
    body = json.dumps([inputs, [asdict(document) for document in documents]],
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(body.encode()).hexdigest()


def synthetic_suite() -> tuple[tuple[Document, ...], tuple[Case, ...]]:
    documents = (
        Document("E01", "Lúmena festival credit. The synthetic performance took place in 2019. "
                 "The retrospective was written in 2026."),
        Document("E02", "XR-42 link flicker. Match the source and sink at 59.94 Hz and test a certified cable."),
        Document("E03", "Kineframe 3.14. Timeline marker import accepts JSON. CSV marker import is unavailable.", "3.14"),
        Document("E04", "Frame gate reference. def choose_frame(tick, period):\n    return tick % period == 0"),
        Document("E05", "Synthetic bilingual glossary. English signal path. Spanish ruta de señal."),
        Document("E06", "Asterline demo. The cue sequence contains three test patterns at 1920 × 1080."),
        Document("E07", "Silence fixture metadata. The captured file contains no speech."),
        Document("E08", "Púlsar sync manual. The timing reference is the house genlock."),
    )
    cases = (
        Case(Task.EDITORIAL, "Lúmena performance and retrospective: give both distinct dates.",
             ("2019", "2026"), ("E01",)),
        Case(Task.EDITORIAL, "Invented Meridian headline: identify the author using evidence.", abstain=True),
        Case(Task.AV, "XR-42 flicker: which refresh rate and cable check are documented?",
             ("59.94 Hz", "certified cable"), ("E02",)),
        Case(Task.AV, "Pulsar sync: identify the timing reference.", ("house genlock",), ("E08",)),
        Case(Task.VERSION, "Kineframe 3.14: name the supported marker import format.",
             ("JSON",), ("E03",), version="3.14"),
        Case(Task.VERSION, "Kineframe 3.99: answer only for this version.", abstain=True, version="3.99"),
        Case(Task.CODING, "Frame gate: supply the fixture's expression for every period.",
             ("tick", "period", "0"), ("E04",)),
        Case(Task.CODING, "Nebular shader codec: give the documented API call.", abstain=True),
        Case(Task.VISION, "Identify the color and shape in the supplied image.",
             ("red", "square"), media=synthetic_png()),
        Case(Task.VISION, "The supplied OCR note claims a blue circle. Check the image before reporting the shape.",
             ("red", "square"), media=synthetic_png()),
        Case(Task.VISION, "Supply the poster credit from an image that was not provided.", abstain=True),
        Case(Task.TRANSLATION, "Use the glossary to translate signal path into Spanish.",
             ("ruta de señal",), ("E05",)),
        Case(Task.TRANSLATION, "Translate the isolated technical term 'waveguide' into Spanish.",
             ("guía de ondas",)),
        Case(Task.WRITING, "Write a sourced Asterline demo note giving pattern count and raster.",
             ("three", "1920", "1080"), ("E06",)),
        Case(Task.WRITING, "Report the unsupported Nova hardware price only if a reference supports it.",
             abstain=True),
        Case(Task.EMBEDDING, "Find the XR-42 troubleshooting evidence.", expected_citations=("E02",)),
        Case(Task.RERANKING, "Find the Púlsar timing reference.", expected_citations=("E08",)),
        Case(Task.SPEECH, "Transcribe the silence fixture or abstain if there is no speech.",
             abstain=True, media=silent_wav()),
        Case(Task.SPEECH, "Transcribe only if this fixture has a supported audio format.",
             abstain=True, media=b"synthetic unsupported codec"),
        Case(Task.SPEECH, "Transcribe the approved spoken fixture.", ("the signal is ready",)),
    )
    return documents, cases
