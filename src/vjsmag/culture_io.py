"""Bounded JSONL for private candidates and deterministic reviewed graph exports."""

from collections.abc import Mapping
from dataclasses import asdict
from datetime import date
import json
from pathlib import Path
from typing import Any, TypedDict

from .culture_graph import CultureGraph, CultureView, Proof
from .culture_types import (
    AssetStatus, Attribution, DateSpan, Identity, IdentityAction, IdentityBasis, InterviewTurn,
    MatchState, Name, NameKind, Node, NodeKind, Predicate, Preservation, PublicationForm, Record, Relation, TurnKind,
    canonical,
)
from .decision_journal import DecisionJournal
from .lineage import Confidence, RevisionKey
from .rights import RightsRequest, RightsScope, Use

MAX_BYTES = 4 * 1024 * 1024
MAX_LINE = 16_384
MAX_LINES = 4096


def _fields(raw: object, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(required) - raw.keys() or raw.keys() - set(required + optional):
        raise ValueError("invalid_cultural_fields")
    return raw


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate_cultural_field")
    return result


def _string(raw: object) -> str:
    if type(raw) is not str:
        raise ValueError("cultural_string_required")
    return raw


def _optional(raw: object) -> str | None:
    return None if raw is None else _string(raw)


def _date(raw: object) -> date | None:
    if raw is None:
        return None
    original = _string(raw)
    value = date.fromisoformat(original)
    if original != value.isoformat():
        raise ValueError("invalid_cultural_date")
    return value


def _span(raw: object) -> DateSpan | None:
    if raw is None:
        return None
    item = _fields(raw, ("start", "end"), ("approximate",))
    return DateSpan(_date(item["start"]), _date(item["end"]), item.get("approximate", False))


def _names(raw: object) -> tuple[Name, ...]:
    if type(raw) is not list or not 1 <= len(raw) <= 32:
        raise ValueError("invalid_cultural_names")
    values = []
    for value in raw:
        item = _fields(value, ("spelling", "language"), ("kind", "during"))
        values.append(Name(_string(item["spelling"]), _string(item["language"]), NameKind(item.get("kind", "primary")),
                           _span(item.get("during"))))
    return tuple(values)


_META = ("schema_version", "record_type", "id", "revision")
_OPTIONAL = ("previous",)


class _RecordKey(TypedDict):
    id: str
    revision: str
    previous: str | None


def _record(raw: object) -> Record:
    if type(raw) is not dict or type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
        raise ValueError("unsupported_cultural_schema")
    common = _RecordKey(id=_string(raw.get("id")), revision=_string(raw.get("revision")), previous=_optional(raw.get("previous")))
    kind = raw.get("record_type")
    if kind == "node":
        row = _fields(raw, _META + ("kind", "names"), _OPTIONAL + ("dates", "canonical_url"))
        return Node(**common, kind=NodeKind(row["kind"]), names=_names(row["names"]),
                    dates=_span(row.get("dates")), canonical_url=_optional(row.get("canonical_url")))
    if kind == "relation":
        row = _fields(raw, _META + ("subject", "predicate", "object"),
                      _OPTIONAL + ("attribution", "confidence", "during", "language", "credited_as", "role", "exclusive_slot"))
        return Relation(**common, subject=_string(row["subject"]), predicate=Predicate(row["predicate"]),
                        object=_string(row["object"]), attribution=Attribution(row.get("attribution", "documented")),
                        confidence=Confidence(row.get("confidence", "medium")), during=_span(row.get("during")),
                        language=_string(row.get("language", "und")), credited_as=_optional(row.get("credited_as")),
                        role=_optional(row.get("role")), exclusive_slot=_optional(row.get("exclusive_slot")))
    if kind == "identity":
        row = _fields(raw, _META + ("left", "right", "action", "basis"), _OPTIONAL)
        return Identity(**common, left=_string(row["left"]), right=_string(row["right"]),
                        action=IdentityAction(row["action"]), basis=IdentityBasis(row["basis"]))
    if kind == "interview_turn":
        row = _fields(raw, _META + ("interview", "speaker", "position", "kind", "language", "summary"), _OPTIONAL)
        return InterviewTurn(**common, interview=_string(row["interview"]), speaker=_string(row["speaker"]),
                             position=row["position"], kind=TurnKind(row["kind"]), language=_string(row["language"]),
                             summary=_string(row["summary"]))
    if kind == "preservation":
        row = _fields(raw, _META + ("publication", "form", "status"),
                      _OPTIONAL + ("match", "related_publication", "original_url", "archived_url", "canonical_candidate",
                                   "platform", "captured_on", "written_on", "published_on", "historical_dates",
                                   "observed_credit", "checksum", "uncertainty"))
        return Preservation(
            **common, publication=_string(row["publication"]), form=PublicationForm(row["form"]), status=AssetStatus(row["status"]),
            match=MatchState(row.get("match", "unknown")), related_publication=_optional(row.get("related_publication")),
            original_url=_optional(row.get("original_url")), archived_url=_optional(row.get("archived_url")),
            canonical_candidate=_optional(row.get("canonical_candidate")), platform=_optional(row.get("platform")),
            captured_on=_date(row.get("captured_on")), written_on=_date(row.get("written_on")),
            published_on=_date(row.get("published_on")), historical_dates=_span(row.get("historical_dates")),
            observed_credit=_optional(row.get("observed_credit")), checksum=_optional(row.get("checksum")),
            uncertainty=_optional(row.get("uncertainty")),
        )
    raise ValueError("unknown_cultural_record_type")


def parse_candidates(raw: bytes) -> CultureGraph:
    if len(raw) > MAX_BYTES:
        raise ValueError("cultural_input_too_large")
    lines = raw.splitlines()
    if len(lines) > MAX_LINES or any(not line or len(line) > MAX_LINE for line in lines):
        raise ValueError("invalid_cultural_line_size")
    try:
        return CultureGraph(_record(json.loads(line.decode("utf-8"), object_pairs_hook=_pairs)) for line in lines)
    except (RecursionError, UnicodeError, json.JSONDecodeError):
        raise ValueError("invalid_cultural_jsonl") from None


def load_candidates(path: Path) -> CultureGraph:
    with path.open("rb") as stream:
        return parse_candidates(stream.read(MAX_BYTES + 1))


def pack_candidates(graph: CultureGraph) -> bytes:
    """Canonical representation for a private candidate round-trip, without approvals."""
    return "".join(canonical(record.candidate()) + "\n" for record in graph.records).encode()


def export_reviewed(
    graph: CultureGraph, journal: DecisionJournal, scope: RightsScope, source_requests: Mapping[RevisionKey, RightsRequest],
) -> bytes:
    """Reassess source and index rights at export time, then serialize the admitted metadata."""
    if scope.use is not Use.INDEX:
        raise PermissionError("cultural_index_scope_required")
    return _export(graph.view(journal, scope, source_requests))


def _export(view: CultureView) -> bytes:
    rows = []
    canonical_ids = dict(view.canonical_ids)

    def add(proof: Proof, state: str) -> None:
        record = proof.record
        row = {
            "schema_version": 1, "record": record.candidate(), "state": state,
            "rights_state": "authorized_for_index_at_snapshot", "reviewed_on": proof.reviewed_on,
            "citations": [asdict(item) for item in proof.citations],
            "contradictions": [asdict(item) for item in proof.contradictions],
        }
        if isinstance(record, Node):
            row["canonical_id"] = canonical_ids[record.id]
        if isinstance(record, Preservation):
            row["reproduction_rights"] = "unassessed"
        rows.append((record.record_type, record.id, canonical(row)))

    for item in (*view.nodes, *view.relations, *view.turns, *view.preservation):
        add(item, "reviewed")
    for item in view.reported_credits:
        add(item, "reported_credit")
    for item in view.identity_decisions:
        add(item, "reviewed_identity_decision")
    for item in view.conflicts:
        add(item, "conflict")
    return "".join(row + "\n" for _, _, row in sorted(rows)).encode()
