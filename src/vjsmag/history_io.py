"""Deterministic, bounded JSONL for private research candidate intake."""

from collections.abc import Iterable
from datetime import date
import json
from pathlib import Path
from typing import Any

from .culture_types import DateSpan, canonical
from .history_research import MAX_ASSERTIONS
from .history_types import (
    Axis, Context, Credit, CreditRole, CreditStatus, DateRole, EntityRef, HistoricalDate, Influence, InfluenceBasis, Observation,
    Promotion, Reading, ResearchAssertion, SourceRole, Terminology, TermUse, Topic, TranslationNote, TranslationStatus,
)
from .lineage import RevisionKey

MAX_BYTES = 4 * 1024 * 1024
MAX_LINE = 8192


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("duplicate_history_field")
    return values


def _date(value: str | None) -> date | None:
    if value is None:
        return None
    parsed = date.fromisoformat(value)
    if value != parsed.isoformat():
        raise ValueError("invalid_history_date")
    return parsed


def _span(*, start: str | None, end: str | None, approximate: bool) -> DateSpan:
    return DateSpan(_date(start), _date(end), approximate)


def _observation(kind: str, **fields: Any) -> Observation:
    if kind == "date":
        fields.update(role=DateRole(fields["role"]), during=_span(**fields["during"]))
        return HistoricalDate(**fields)
    if kind == "influence":
        fields.update(precursor=EntityRef(**fields["precursor"]), basis=InfluenceBasis(fields["basis"]))
        return Influence(**fields)
    if kind == "reading":
        fields["axis"] = Axis(fields["axis"])
        return Reading(**fields)
    if kind == "context":
        fields.update(axis=Axis(fields["axis"]), local_context=EntityRef(**fields["local_context"]))
        return Context(**fields)
    if kind == "terminology":
        fields.update(use=TermUse(fields["use"]), event=_span(**fields["event"]), attested_from=_date(fields["attested_from"]))
        return Terminology(**fields)
    if kind == "translation_note":
        fields["status"] = TranslationStatus(fields["status"])
        return TranslationNote(**fields)
    if kind == "credit":
        fields.update(contributor=EntityRef(**fields["contributor"]), role=CreditRole(fields["role"]),
                      status=CreditStatus(fields["status"]))
        return Credit(**fields)
    if kind == "promotion":
        return Promotion(**fields)
    raise ValueError("unknown_history_observation")


def _assertion(schema_version: int, **fields: Any) -> ResearchAssertion:
    if type(schema_version) is not int or schema_version != ResearchAssertion.schema_version:
        raise ValueError("unsupported_history_schema")
    attribution = fields["attributed_to"]
    fields.update(
        topic=Topic(fields["topic"]), subject=EntityRef(**fields["subject"]), source=RevisionKey(**fields["source"]),
        source_role=SourceRole(fields["source_role"]), observation=_observation(**fields["observation"]),
        attributed_to=None if attribution is None else EntityRef(**attribution),
    )
    if "previous" not in fields:
        raise ValueError("history_previous_field_required")
    return ResearchAssertion(**fields)


def parse_candidates(raw: bytes) -> tuple[ResearchAssertion, ...]:
    if len(raw) > MAX_BYTES:
        raise ValueError("history_input_too_large")
    lines = raw.splitlines()
    if len(lines) > MAX_ASSERTIONS or any(not line or len(line) > MAX_LINE for line in lines):
        raise ValueError("invalid_history_line_size")
    rows = []
    seen = set()
    for line in lines:
        try:
            row = _assertion(**json.loads(line.decode("utf-8"), object_pairs_hook=_pairs))
        except (KeyError, TypeError, ValueError, RecursionError):
            raise ValueError("invalid_history_candidate") from None
        key = (row.id, row.revision)
        if key in seen:
            raise ValueError("duplicate_history_revision")
        seen.add(key)
        rows.append(row)
    return tuple(sorted(rows, key=lambda row: (row.id, row.revision)))


def load_candidates(path: Path) -> tuple[ResearchAssertion, ...]:
    with path.open("rb") as stream:
        return parse_candidates(stream.read(MAX_BYTES + 1))


def pack_candidates(rows: Iterable[ResearchAssertion]) -> bytes:
    """Serialize unreviewed candidate content to local storage only."""
    ordered = sorted(rows, key=lambda row: (row.id, row.revision))
    return "".join(canonical(row.candidate()) + "\n" for row in ordered).encode()
