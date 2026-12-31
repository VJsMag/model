"""Conservative offline extraction of candidate assertions from editorial drafts."""

from dataclasses import dataclass
import re

from .culture_types import identifier
from .evidence import stable_id
from .fact_claims import Facet, Quantity, Span, Unit
from .lineage import text

MAX_TEXT = 32768
MAX_CANDIDATES = 256

# Quotation ranges protect punctuation and conjunctions inside testimony.
_QUOTES = re.compile(r'“([^”\n]+)”|"([^"\n]+)"|«([^»\n]+)»|„([^“\n]+)“')
_BOUNDARY = re.compile(r"\n+|[.!?;](?=\s|$)")
_COORDINATOR = re.compile(r",?\s+(?:and|but|whereas)\s+", re.IGNORECASE)
_PREDICATE = re.compile(
    r"\b(?:is|are|was|were|has|have|supports?|adds?|requires?|uses?|contains?|performed|played|said|reported|"
    r"measured|runs?|ships?|released|recorded|holds?|excludes?|includes?|credits?|drew|caused|reproduced|"
    r"decodes?|encodes?|generates?|renders?|delivers?|provides?)\b",
    re.IGNORECASE,
)
_ABBREVIATION = re.compile(r"(?:\b(?:dr|mr|mrs|ms|prof|fig|no|vs|e\.g|i\.e|etc)|\b[A-Z])\.$", re.IGNORECASE)
_UNIT_FORMS = {item.value: item for item in Unit if item is not Unit.COUNT}
_UNIT_FORMS.update({"µs": Unit.US, "μs": Unit.US, "FPS": Unit.FPS, "frames per second": Unit.FPS})
_UNITS = "|".join(re.escape(value) for value in sorted(_UNIT_FORMS, key=len, reverse=True))
_NUMERIC = re.compile(rf"(?<![\w/.,-])(?P<amount>[0-9]{{1,14}}(?:[./][0-9]{{1,10}})?)"
                      rf"\s*(?P<unit>{_UNITS})(?![\w/])")
_VERSION = re.compile(r"\b(?:(?:version|release|build|firmware)\s+v?|v)([0-9]+(?:\.[0-9]+)+(?:[-+][A-Za-z0-9.-]+)?)",
                      re.IGNORECASE)
_HINTS = {
    Facet.SOFTWARE_VERSION: r"\b(?:version|release|update|build)\b|\bv[0-9]+\.[0-9]+",
    Facet.CODEC: r"\b(?:codec|encode|decode|container|av1|hevc|prores|dnxhr|h\.?26[45])\b",
    Facet.HARDWARE: r"\b(?:hardware|firmware|vram|ram|ports?|watts|specification|revision)\b",
    Facet.FRAME_RATE: r"\b(?:fps|frames per second|frame[ -]rate|cadence)\b",
    Facet.PROTOCOL: r"\b(?:ndi|sdi|smpte|aes67|dante|midi|osc|ptp|hdmi|dmx512|protocol|displayport|art-net|sacn)\b",
    Facet.CREDIT: r"\b(?:credits?|directed|visuals by|byline|created|projected|designed)\b",
    Facet.EVENT_DATE: r"\b(?:on|from)\s+\d{4}-\d{2}-\d{2}\b|\b(?:scheduled|postponed|programme|edition)\b",
    Facet.APPEARANCE: r"\b(?:performed|appeared|premiered|headlined|played|screened)\b",
    Facet.MEASUREMENT: r"\b(?:measured|bench|median|p95|latency|throughput|average)\b",
    Facet.DIAGNOSIS: r"\b(?:fault|caused|diagnosed|failure|hypothesis|reproduced)\b",
    Facet.READING: r"\b(?:in my reading|argues|interprets|criticism|interpretation)\b",
}
_HINT_PATTERNS = {facet: re.compile(pattern, re.IGNORECASE) for facet, pattern in _HINTS.items()}


@dataclass(frozen=True)
class DraftText:
    id: str
    revision: str
    body: str

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.revision)
        text(self.body, limit=MAX_TEXT)

    @property
    def digest(self) -> str:
        return stable_id("fact-draft-v1", self.id, self.revision, self.body)


@dataclass(frozen=True)
class NumericLiteral:
    span: Span
    quantity: Quantity


@dataclass(frozen=True)
class Candidate:
    id: str
    span: Span
    sentence: Span
    original: str
    facets: tuple[Facet, ...]
    quotations: tuple[Span, ...]
    quantities: tuple[NumericLiteral, ...]
    versions: tuple[str, ...]


def numeric_literals(value: str, *, offset: int = 0) -> tuple[NumericLiteral, ...]:
    results = []
    for match in _NUMERIC.finditer(value):
        try:
            number = Quantity(match["amount"], _UNIT_FORMS[match["unit"]])
        except ValueError:
            continue
        results.append(NumericLiteral(Span(offset + match.start(), offset + match.end()), number))
    return tuple(results)


def _trim(body: str, start: int, end: int) -> Span | None:
    raw = body[start:end]
    front = len(raw) - len(raw.lstrip())
    back = len(raw.rstrip())
    return Span(start + front, start + back) if front < back else None


def _quoted(body: str) -> tuple[tuple[Span, Span], ...]:
    ranges = []
    for match in _QUOTES.finditer(body):
        group = next(group for group in range(1, 5) if match.start(group) != -1)
        ranges.append((Span(match.start(), match.end()), Span(match.start(group), match.end(group))))
    return tuple(ranges)


def _masked(body: str, quotes: tuple[tuple[Span, Span], ...]) -> str:
    pieces = []
    start = 0
    for quote, _ in quotes:
        pieces.append(body[start:quote.start])
        # Preserve text positions without letting sentence or coordinator patterns read the quotation.
        pieces.append("x" * (quote.end - quote.start))
        start = quote.end
    pieces.append(body[start:])
    return "".join(pieces)


def _sentences(body: str, masked: str) -> tuple[Span, ...]:
    results = []
    start = 0
    for match in _BOUNDARY.finditer(masked):
        token = match.group()
        if token == "." and _ABBREVIATION.search(masked[max(start, match.start() - 12):match.end()]):
            continue
        end = match.start() if token.startswith("\n") else match.end()
        if (span := _trim(body, start, end)) is not None:
            results.append(span)
        start = match.end()
    if (span := _trim(body, start, len(body))) is not None:
        results.append(span)
    return tuple(results)


def _clauses(body: str, masked: str, sentence: Span) -> tuple[Span, ...]:
    chunks = []
    start = sentence.start
    remaining = sentence.get(masked)
    turns = tuple(_COORDINATOR.finditer(remaining))
    for index, match in enumerate(turns):
        cut_at = sentence.start + match.start()
        next_start = sentence.start + match.end()
        next_end = sentence.start + turns[index + 1].start() if index + 1 < len(turns) else sentence.end
        if _PREDICATE.search(masked[start:cut_at]) and _PREDICATE.search(masked[next_start:next_end]):
            if (span := _trim(body, start, cut_at)) is not None:
                chunks.append(span)
            start = next_start
    if (span := _trim(body, start, sentence.end)) is not None:
        chunks.append(span)
    return tuple(chunks)


def extract_claims(draft: DraftText) -> tuple[Candidate, ...]:
    """Return original character ranges; an editor supplies the structured reading."""
    body, signature = draft.body, draft.digest
    quotes = _quoted(body)
    masked = _masked(body, quotes)
    results: list[Candidate] = []
    for sentence in _sentences(body, masked):
        for clause in _clauses(body, masked, sentence):
            if len(results) >= MAX_CANDIDATES:
                raise ValueError("fact_candidate_limit")
            literal = clause.get(body)
            embedded = tuple(inner for full, inner in quotes if clause.start <= full.start and full.end <= clause.end)
            facets = tuple(facet for facet, pattern in _HINT_PATTERNS.items() if pattern.search(clause.get(masked)))
            if embedded:
                facets = (Facet.QUOTE, *facets)
            identity = stable_id("fact-candidate-v1", signature, str(clause.start), str(clause.end), literal)
            results.append(Candidate(identity, clause, sentence, literal, facets, embedded,
                                     numeric_literals(clause.get(masked), offset=clause.start),
                                     tuple(match.group(1).rstrip(".") for match in _VERSION.finditer(clause.get(masked)))))
    return tuple(results)


def main(argv: list[str] | None = None) -> int:
    import argparse
    from dataclasses import asdict
    from pathlib import Path

    from .desk_io import json_record

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", type=Path)
    parser.add_argument("--id", required=True)
    parser.add_argument("--revision", required=True)
    options = parser.parse_args(argv)
    try:
        with options.draft.open("rb") as stream:
            raw = stream.read(MAX_TEXT + 1)
        if len(raw) > MAX_TEXT:
            raise ValueError("fact_draft_too_large")
        draft = DraftText(options.id, options.revision, raw.decode("utf-8"))
        candidates = extract_claims(draft)
    except (OSError, ValueError):
        parser.exit(2, "fact_candidate_input_invalid\n")
    print(json_record({"schema_version": 1, "draft_revision": draft.revision, "draft_digest": draft.digest,
                       "candidates": [asdict(candidate) for candidate in candidates]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
