"""Section-aware retrieval and lossless context packing of reviewed local evidence."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass
from enum import StrEnum
import re
import sqlite3

from .decision_journal import WorkstationEvidence
from .lineage import ClaimKind, text
from .long_documents import Location
from .retrieval import normalize
from .workstation_files import digest_value, encode

_MAX_RECORDS = 2_000
_MAX_BYTES = 16 * 1024**2
_MAX_CANDIDATES = 25
_CHUNK = 256
# Catch common explicit references that need review. The declared link graph can cover other languages and forms.
_REFERENCE = re.compile(
    r"\b(?:see|refer to|voir|véase|véase la|véase el|siehe)\s+(?:the\s+)?"
    r"((?:table|tableau|tabla|tabelle|section|sección|abschnitt)\s+[A-Z]?\d+(?:\.\d+)*)\b", re.I
)
_FOOTNOTE = re.compile(r"(\[\^[A-Za-z0-9._-]{1,48}\])(?!:)")


class Strategy(StrEnum):
    HIERARCHICAL = "hierarchical"
    FIXED = "fixed"


@dataclass(frozen=True)
class Facet:
    name: str
    query: str
    version: str | None = None
    compare_versions: bool = False

    def __post_init__(self) -> None:
        text(self.name, limit=80)
        text(self.query, limit=512)
        if not _terms(self.query) or type(self.compare_versions) is not bool:
            raise ValueError("invalid_facet")
        if self.version is not None:
            text(self.version, limit=128)
            if self.compare_versions:
                raise ValueError("choose_exact_version_or_comparison")


@dataclass(frozen=True)
class Reference:
    origin: str
    target: str
    label: str

    def __post_init__(self) -> None:
        digest_value(self.origin)
        digest_value(self.target)
        text(self.label, limit=120)
        if self.origin == self.target:
            raise ValueError("self_reference")


@dataclass(frozen=True)
class Request:
    facets: tuple[Facet, ...]
    references: tuple[Reference, ...] = ()
    window: int = 8192
    reserve: int = 512

    def __post_init__(self) -> None:
        if not 1 <= len(self.facets) <= 8 or len({facet.name for facet in self.facets}) != len(self.facets):
            raise ValueError("invalid_facet_count")
        if len(self.references) > 4000 or len(set(self.references)) != len(self.references):
            raise ValueError("invalid_reference_count")
        if (type(self.window) is not int or type(self.reserve) is not int
                or not 0 <= self.reserve < self.window <= 262144):
            raise ValueError("invalid_context_budget")


@dataclass(frozen=True)
class FacetResult:
    name: str
    status: str
    ranked_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    finding_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContextResult:
    status: str
    unit: str
    used: int
    available: int
    facets: tuple[FacetResult, ...]
    # The exact serialized text that was measured. It is absent on abstention.
    context: str | None = None


def _terms(query: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(re.findall(r"[^\W_]+", normalize(query), re.UNICODE)))[:32]


@dataclass(frozen=True)
class _Record:
    evidence: WorkstationEvidence
    location: Location

    @property
    def version(self) -> str | None:
        return self.evidence.version or self.evidence.source_version


def _records(approved: tuple[WorkstationEvidence, ...]) -> dict[str, _Record]:
    if len(approved) > _MAX_RECORDS or sum(
        len(item.passage.encode()) + len(item.statement.encode()) + len((item.limitations or "").encode())
        for item in approved
    ) > _MAX_BYTES:
        raise ValueError("long_context_collection_limit")
    records = {}
    seen: set[tuple[str, str, int | None, int, int]] = set()
    for item in sorted(approved, key=lambda evidence: evidence.binding_id):
        location = Location.from_locator(item.citation.locator)
        locator = item.citation.locator
        if locator.end - locator.start != len(item.passage):
            raise ValueError("passage_length_mismatch")
        if item.version is not None and item.source_version is not None and item.version != item.source_version:
            raise ValueError("source_claim_version_mismatch")
        position = (item.citation.source.id, item.citation.snapshot_sha256, locator.page, locator.start, locator.end)
        if item.binding_id in records or position in seen:
            raise ValueError("duplicate_document_position")
        seen.add(position)
        records[item.binding_id] = _Record(item, location)
    return records


def _rank(db: sqlite3.Connection, records: dict[str, _Record], facet: Facet) -> tuple[tuple[str, ...], bool]:
    match = " AND ".join('"' + word + '"' for word in _terms(facet.query))
    candidates = db.execute(
        "SELECT binding, bm25(docs, 1, 3, 0) FROM docs WHERE docs MATCH ? ORDER BY 2, rowid", (match,)
    )
    ids: dict[str, None] = {}
    for binding, _ in candidates:
        if facet.version is None or facet.version == records[binding].version:
            ids[binding] = None
        if len(ids) > _MAX_CANDIDATES:
            return tuple(ids)[:_MAX_CANDIDATES], True
    return tuple(ids), False


def _heading(record: _Record) -> str:
    path = " ".join(section.title for section in record.location.sections)
    return normalize(" ".join((path, record.location.label or "")))


def _fixed_rows(records: dict[str, _Record]) -> list[tuple[str, str, str]]:
    # Feed the same approved path labels and passages to the fixed baseline as flat text.
    pages: dict[tuple[str, int | None], list[_Record]] = defaultdict(list)
    for record in records.values():
        citation = record.evidence.citation
        pages[(citation.source.id, citation.locator.page)].append(record)
    rows = []
    for blocks in pages.values():
        merged = []
        bounds = []
        offset = 0
        previous = None
        for block in sorted(blocks, key=lambda row: row.evidence.citation.locator.start):
            heading = _heading(block)
            body = normalize(block.evidence.passage)
            part = f"{heading}\n{body}\n" if heading != previous else f"{body}\n"
            merged.append(part)
            bounds.append((offset, offset + len(part), block.evidence.binding_id))
            offset += len(part)
            previous = heading
        flat = "".join(merged)
        cursor = 0
        for start in range(0, len(flat), _CHUNK):
            end = start + _CHUNK
            chunk = flat[start:end]
            while bounds[cursor][1] <= start:
                cursor += 1
            index = cursor
            while index < len(bounds) and bounds[index][0] < end:
                rows.append(("", chunk, bounds[index][2]))
                index += 1
    return rows


def _rank_all(records: dict[str, _Record], facets: tuple[Facet, ...], strategy: Strategy
              ) -> tuple[tuple[tuple[str, ...], bool], ...]:
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE docs USING fts5(section, body, binding UNINDEXED)")
        rows = ([
            (_heading(record), normalize(record.evidence.passage), binding) for binding, record in records.items()
        ] if strategy is Strategy.HIERARCHICAL else _fixed_rows(records))
        db.executemany("INSERT INTO docs VALUES (?, ?, ?)", rows)
        return tuple(_rank(db, records, facet) for facet in facets)


def _reference_label(label: str) -> str:
    return " ".join(normalize(label).split())


class _References:
    def __init__(self, records: dict[str, _Record], links: tuple[Reference, ...]):
        self.records = records
        self.links: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        for link in links:
            self.links[link.origin][_reference_label(link.label)].add(link.target)

    def closure(self, root: str) -> tuple[str, ...] | None:
        seen: dict[str, None] = {}
        pending = [root]
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            if key not in self.records or len(seen) >= _MAX_CANDIDATES:
                return None
            record = self.records[key]
            outgoing = self.links.get(key, {})
            passage = record.evidence.passage
            required = {_reference_label(label) for label in _REFERENCE.findall(passage) + _FOOTNOTE.findall(passage)}
            if not required <= outgoing.keys() or any(len(targets) != 1 for targets in outgoing.values()):
                return None
            targets = {target for result in outgoing.values() for target in result}
            version = record.version
            for target in targets:
                other = self.records.get(target)
                if other is None or (version is not None and other.version not in (None, version)):
                    return None
            seen[key] = None
            # Repeated/circular references are emitted once.
            pending.extend(sorted(targets, reverse=True))
        return tuple(seen)

    def edges(self, ids: dict[str, None]) -> list[dict[str, str]]:
        return [{"from": key, "label": label, "target": target}
                for key in ids for label, targets in sorted(self.links.get(key, {}).items())
                for target in sorted(targets)]


def _select(facet: Facet, ranked: tuple[str, ...], records: dict[str, _Record]
            ) -> tuple[str, tuple[tuple[str, ...], ...]]:
    if not ranked:
        return "missing_evidence", ()
    versions: dict[str | None, dict[tuple[str, str | None, ClaimKind | None], list[str]]] = {}
    for key in ranked:
        evidence = records[key].evidence
        statement = (evidence.statement, evidence.limitations, evidence.claim_kind)
        versions.setdefault(records[key].version, {}).setdefault(statement, []).append(key)
    if any(len(by_claim) > 1 for by_claim in versions.values()):
        # Review different exact statements manually. Ranking or authority cannot settle a dispute.
        return "differing_reviewed_statements", ()
    if facet.compare_versions and (len(versions) < 2 or None in versions):
        return "version_comparison_incomplete", ()
    if len(versions) > 1 and not facet.compare_versions:
        return "version_scope_required", ()
    choices = tuple(tuple(next(iter(by_claim.values()))) for by_claim in versions.values())
    return ("version_comparison" if facet.compare_versions else "covered"), choices


def _bundles(choices: tuple[tuple[str, ...], ...], refs: _References
             ) -> tuple[tuple[tuple[str, ...], ...], ...]:
    available = []
    for group in choices:
        valid = tuple(bundle for key in group if (bundle := refs.closure(key)) is not None)
        if not valid:
            return ()
        available.append(valid)
    return tuple(available)


def _collapse(bundles: list[tuple[str, ...]]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(key for bundle in bundles for key in bundle))


def _render(request: Request, findings: tuple[FacetResult, ...], records: dict[str, _Record],
            refs: _References) -> str:
    ids = dict.fromkeys(key for result in findings for key in result.evidence_ids)
    excerpts = []
    for key in ids:
        item = records[key].evidence
        excerpts.append({"id": key, "claim": asdict(item.claim), "version": records[key].version, "source_version": item.source_version,
                         "reviewed_statement": item.statement, "limitations": item.limitations,
                         "claim_kind": item.claim_kind, "passage": item.passage,
                         "citation": asdict(item.citation)})
    return encode({
        "kind": "local_review_context",
        "facets": [{"name": result.name, "query": facet.query, "version": facet.version,
                    "status": result.status, "finding_ids": result.finding_ids,
                    "evidence_ids": result.evidence_ids}
                   for facet, result in zip(request.facets, findings, strict=True)],
        "excerpts": excerpts,
        "references": refs.edges(ids),
    }).decode()


def assemble(approved: tuple[WorkstationEvidence, ...], request: Request, *,
             strategy: Strategy = Strategy.HIERARCHICAL,
             token_count: Callable[[str], int] | None = None) -> ContextResult:
    """Pack reviewed units atomically. The caller supplies authority and, optionally, the real tokenizer."""
    if type(strategy) is not Strategy:
        raise ValueError("unknown_retrieval_strategy")
    available = request.window - request.reserve
    unit = "tokens" if token_count is not None else "utf8_bytes"
    records = _records(approved)
    refs = _References(records, request.references)
    rankings = _rank_all(records, request.facets, strategy)
    results = []
    alternate = []
    for facet, (ranked, truncated) in zip(request.facets, rankings, strict=True):
        choices: tuple[tuple[str, ...], ...]
        if truncated:
            status, choices = "narrow_query_required", ()
        else:
            status, choices = _select(facet, ranked, records)
        bundles = _bundles(choices, refs)
        if choices and not bundles:
            status = "unresolved_reference"
        best = [group[0] for group in bundles]
        # Alternatives have the same exact reviewed statement, qualifications and version.
        smallest = [group[0] if len(group) == 1 else min(group, key=lambda cluster: sum(
            len(encode(asdict(records[key].evidence))) for key in cluster
        )) for group in bundles]
        results.append(FacetResult(facet.name, status, ranked, _collapse(best), tuple(group[0] for group in best)))
        alternate.append(FacetResult(facet.name, status, ranked, _collapse(smallest), tuple(group[0] for group in smallest)))

    findings = tuple(results)
    if any(not result.evidence_ids for result in findings):
        return ContextResult("abstain", unit, 0, available, findings)
    alternatives = tuple(alternate)
    options = (findings,) if alternatives == findings else (findings, alternatives)
    for selected in options:
        rendered = _render(request, selected, records, refs)
        utf8_bytes = len(rendered.encode())
        if utf8_bytes > 262144:
            continue
        size = token_count(rendered) if token_count is not None else utf8_bytes
        if type(size) is not int or size < 1:
            raise ValueError("invalid_context_count")
        if size <= available:
            return ContextResult("review_context", unit, size, available, selected, rendered)
    return ContextResult("context_budget_exceeded", unit, 0, available, findings)
