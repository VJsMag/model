"""Bounded local fact-check input packets. Loading confers no review or rights."""

from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
from typing import Any

from .fact_check import MAX_ANNOTATIONS, Assertion
from .fact_claims import (
    Annotation, Appearance, Basis, CodecDirection, CodecMode, Context, Credit, DateReport, DateRole, Diagnosis, Facet,
    Measurement, Proposition, ProtocolMode, Quantity, Quote, Release, ReleaseState, Span, Unit, Value, WireRole,
)
from .fact_extract import MAX_CANDIDATES, DraftText
from .signal_types import Protocol

MAX_INPUT = 4 * 1024 * 1024


@dataclass(frozen=True)
class ReviewInput:
    draft: DraftText
    assertions: tuple[Assertion, ...]
    annotations: tuple[Annotation, ...]


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate_fact_json_key")
    return result


def _array(data: object, limit: int) -> list:
    if type(data) is not list or len(data) > limit:
        raise ValueError("invalid_fact_json_array")
    return data


def _day(value: str) -> date:
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("invalid_fact_json_day")
    return result


def _context(*, on: str | None = None, **fields: Any) -> Context:
    return Context(on=None if on is None else _day(on), **fields)


def _quantity(*, magnitude: str, unit: str) -> Quantity:
    return Quantity(magnitude, Unit(unit))


def _value(facet: Facet, data: Any) -> Value:
    if facet is Facet.READING:
        if type(data) is not str:
            raise ValueError("invalid_fact_reading")
        return data
    if type(data) is not dict:
        raise ValueError("invalid_fact_json_value")
    match facet:
        case Facet.SOFTWARE_VERSION:
            return Release(**{**data, "state": ReleaseState(data["state"]), "on": _day(data["on"])})
        case Facet.CODEC:
            return CodecMode(**{**data, "direction": CodecDirection(data["direction"])})
        case Facet.FRAME_RATE | Facet.HARDWARE:
            return _quantity(**data)
        case Facet.PROTOCOL:
            return ProtocolMode(**{**data, "direction": WireRole(data["direction"]), "protocol": Protocol(data["protocol"])})
        case Facet.CREDIT:
            return Credit(**data)
        case Facet.EVENT_DATE:
            return DateReport(**{**data, "role": DateRole(data["role"]), "first": _day(data["first"]), "last": _day(data["last"])})
        case Facet.APPEARANCE:
            return Appearance(**data)
        case Facet.QUOTE:
            return Quote(**data)
        case Facet.MEASUREMENT:
            return Measurement(**{**data, "reading": _quantity(**data["reading"])})
        case Facet.DIAGNOSIS:
            return Diagnosis(**data)
    raise ValueError("unknown_fact_json_value")


def _proposition(*, facet: str, basis: str, context: dict, value: Any, predicate: str) -> Proposition:
    kind = Facet(facet)
    return Proposition(kind, _context(**context), predicate, Basis(basis), _value(kind, value))


def _binding(*, candidate_id: str, proposition: dict) -> Assertion:
    return Assertion(candidate_id, _proposition(**proposition))


def _annotation(*, excerpt: dict, proposition: dict, **fields: Any) -> Annotation:
    return Annotation(excerpt=Span(**excerpt), proposition=_proposition(**proposition), **fields)


def parse_input(raw: bytes) -> ReviewInput:
    if len(raw) > MAX_INPUT:
        raise ValueError("fact_input_too_large")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
        if (type(data) is not dict or set(data) != {"schema_version", "draft", "assertions", "annotations"}
                or type(data["schema_version"]) is not int or data["schema_version"] != 1):
            raise ValueError("invalid_fact_input_schema")
        return ReviewInput(
            DraftText(**data["draft"]),
            tuple(_binding(**row) for row in _array(data["assertions"], MAX_CANDIDATES)),
            tuple(_annotation(**row) for row in _array(data["annotations"], MAX_ANNOTATIONS)),
        )
    except (UnicodeError, RecursionError, KeyError, TypeError, ValueError):
        raise ValueError("invalid_fact_input") from None


def load_input(path: Path) -> ReviewInput:
    with path.open("rb") as stream:
        return parse_input(stream.read(MAX_INPUT + 1))
