"""Run answer-free packets through the actual scoped retrieval and local model adapters."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import resource
import sys
import tempfile
from threading import Event
from time import monotonic_ns

from .benchmark_cases import Case, Document, Reply
from .benchmark_metrics import Task
from .benchmark_runner import Failure, Limits, RetrievalBaseline, Session
from .benchmark_runtime import Artifact, local_factory
from .independent_cases import Access, Domain, Operation, Request, Route
from .retrieval_index import Mode
from .retrieval_ranking import words


class CharacterVectors:
    """Feature hashing of local character trigrams. No embeddings are fitted or downloaded."""

    fingerprint = "eval-char-trigram-sha256-256-v1"
    dimensions = 256

    def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        result = []
        for text in texts:
            vector = [0.0] * self.dimensions
            for token in set(words(text)):
                padded = "^" + token + "$"
                for index in range(len(padded) - 2):
                    slot = sha256(padded[index:index + 3].encode()).digest()[0]
                    vector[slot] += 1
            result.append(tuple(vector))
        return tuple(result)


def calculate(operation: Operation, operands: tuple[int, ...]) -> str:
    values = tuple(Decimal(number) for number in operands)
    match operation:
        case Operation.LED_PIXELS:
            a, b, columns, rows = values
            output, unit = a * b * columns * rows, "pixels"
        case Operation.THROW_M:
            width_mm, ratio_milli = values
            output, unit = width_mm * ratio_milli / 1_000_000, "m"
        case Operation.BUFFER_MS:
            samples, hertz = values
            output, unit = samples * 1000 / hertz, "ms"
        case Operation.VIDEO_MBPS:
            width, height, frames, bits_per_pixel = values
            output, unit = width * height * frames * bits_per_pixel / 1_000_000, "Mb/s"
        case Operation.STORAGE_MB:
            bits_per_second, seconds = values
            output, unit = bits_per_second * seconds / 8_000_000, "MB"
        case Operation.BEAT_MS:
            bpm, = values
            output, unit = Decimal(60_000) / bpm, "ms"
        case Operation.SYNC_FRAMES:
            interval_ms, frames_per_second = values
            output, unit = interval_ms * frames_per_second / 1000, "frames"
        case Operation.RGB_CODES:
            bits, = operands
            output, unit = Decimal(2 ** bits), "code values"
    return f"{output.quantize(Decimal('0.001')):.3f} {unit}"


def documents(request: Request) -> tuple[Document, ...]:
    return tuple(Document(doc.id, doc.body, doc.version) for doc in request.documents
                 if doc.access is Access.PUBLIC and doc.body is not None
                 and (request.version is None or request.version == doc.version))


def task_for(request: Request) -> Task:
    if request.image:
        return Task.VISION
    return {
        Domain.EDITORIAL: Task.EDITORIAL, Domain.HISTORY: Task.EDITORIAL, Domain.CREATIVE_CODING: Task.CODING,
    }.get(request.domain, Task.AV)


def query(request: Request) -> Case:
    # Benchmark Case requires a rubric presence for valid queries. This input-only
    # adapter sets the neutral flag; it is never sent as part of the wire request.
    return Case(task_for(request), request.query or request.prompt, abstain=True, version=request.version)


def _retrieve(request: Request, scratch: Path, mode: Mode, deadline: int) -> tuple[Document, ...]:
    allowed = documents(request)
    if not request.query or not allowed:
        return ()
    baseline = RetrievalBaseline(allowed, scratch, deadline,
                                 embedder=CharacterVectors() if mode is Mode.HYBRID else None)
    try:
        return baseline.retrieve(query(request), mode=mode)[:5]
    finally:
        baseline.close()


@dataclass(frozen=True)
class Trial:
    case_id: str
    repeat: int
    status: str
    reason: str | None = None
    ranked: tuple[str, ...] = ()
    output: str = ""
    cited: tuple[str, ...] = ()
    abstained: bool = False
    latency_us: int | None = None
    peak_rss_bytes: int | None = None
    peak_vram_bytes: int | None = None


def _memory() -> int:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1024 if sys.platform == "linux" else 1)


def _unavailable(case: Request, route: Route, session: Session | None, reason: str) -> str | None:
    if route is Route.CALCULATOR and case.operation is None:
        return "unsupported_case_type"
    if route in {Route.LEXICAL, Route.HYBRID} and case.query is None:
        return "unsupported_case_type"
    if route is Route.LANGUAGE and case.image is not None or route is Route.MULTIMODAL and case.image is None:
        return "unsupported_case_type"
    if route in {Route.LANGUAGE, Route.MULTIMODAL} and session is None:
        return reason
    return None


def execute(
    cases: tuple[Request, ...], route: Route, root: Path, repeats: int,
    model: Artifact | None = None,
) -> tuple[tuple[Trial, ...], dict]:
    from .benchmark_runner import Work

    failure = "no_approved_local_artifact"
    session = None
    artifact_sha = runtime_sha = None
    startup_us = None
    limits = Limits()
    if model is not None:
        profile = model.profile(4096)
        needed = {Task.VISION} if route is Route.MULTIMODAL else {task_for(case) for case in cases if case.image is None}
        if route not in {Route.LANGUAGE, Route.MULTIMODAL} or not needed <= profile.modalities:
            raise ValueError("model_route_profile_mismatch")
        artifact_sha, runtime_sha = profile.artifact_sha256, profile.runtime_sha256
        try:
            started = monotonic_ns()
            session = local_factory(model, profile, limits, Event())(started + limits.wall_seconds * 10**9)
            startup_us = (monotonic_ns() - started) // 1000
        except Failure as exc:
            failure = "local_model_" + exc.code.value
        except OSError:
            failure = "local_model_runtime_unavailable"
    result = []
    try:
        with tempfile.TemporaryDirectory(dir=root) as directory:
            scratch = Path(directory)
            for repeat in range(1, repeats + 1):
                for case in cases:
                    reason = _unavailable(case, route, session, failure)
                    if reason is not None:
                        result.append(Trial(case.id, repeat, "NOT EXECUTED", reason))
                        continue
                    started = monotonic_ns()
                    deadline = started + limits.wall_seconds * 10**9
                    ranked: tuple[Document, ...] = ()
                    rss = vram = None
                    try:
                        if route is Route.CALCULATOR and case.operation is not None:
                            reply = Reply(calculate(case.operation, case.operands))
                        else:
                            ranked = _retrieve(case, scratch, Mode.LEXICAL if route is Route.LEXICAL else Mode.HYBRID, deadline)
                            labels = tuple(doc.label for doc in ranked)
                            if session is None:
                                reply = Reply("\n".join(doc.passage for doc in ranked), labels, not labels)
                            else:
                                # Send only runtime input and permitted retrieved passages. Never open the gold file here.
                                task = Case(task_for(case), case.prompt, abstain=True, media=case.image)
                                answer = session.run(Work(task, ranked), deadline)
                                reply, rss, vram = answer.reply, answer.peak_rss_bytes, answer.peak_vram_bytes
                        result.append(Trial(case.id, repeat, "EXECUTED", ranked=tuple(doc.label for doc in ranked),
                                            output=reply.text, cited=reply.cited, abstained=reply.abstain,
                                            latency_us=(monotonic_ns() - started) // 1000,
                                            peak_rss_bytes=rss if session is not None else _memory(), peak_vram_bytes=vram))
                    except (Failure, OSError, ValueError):
                        result.append(Trial(case.id, repeat, "ERROR", "route_failure",
                                            latency_us=(monotonic_ns() - started) // 1000))
                        if session is not None:
                            session.close()
                            session = None
                            failure = "local_model_session_failed"
    finally:
        if session is not None:
            session.close()
    return tuple(result), {"artifact_sha256": artifact_sha, "runtime_sha256": runtime_sha, "startup_us": startup_us}
