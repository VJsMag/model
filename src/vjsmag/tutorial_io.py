"""Strict local JSON formats for candidate tutorials and synthetic evaluation cases."""

from collections.abc import Callable
from dataclasses import asdict
from datetime import date
import json
from pathlib import Path
from typing import Any

from .lineage import Locator, LocatorKind, RevisionKey
from .rehearsal_eval import Case
from .signal_types import Essence, Protocol
from .software import ReleaseKey
from .software_import import parse_environment
from .tutorials import (
    Branch, Category, Checkpoint, Comparator, HardwarePin, Level, Outcome, Prerequisite, Recovery, RecoveryAction,
    ReviewWindow, Rig, Sample, SignalLeg, SoftwarePin, SourcePin, Step, Tutorial, canonical, sample,
)

MAX_BYTES = 262_144


def _object(raw: object, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(required) - raw.keys() or raw.keys() - set(required + optional):
        raise ValueError("invalid_tutorial_fields")
    return raw


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    record = dict(items)
    if len(record) != len(items):
        raise ValueError("duplicate_tutorial_field")
    return record


def _decode(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BYTES:
        raise ValueError("tutorial_input_too_large")
    try:
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        raise ValueError("invalid_tutorial_json") from None
    if type(record) is not dict or type(record.get("schema_version")) is not int or record["schema_version"] != 1:
        raise ValueError("unsupported_tutorial_schema")
    return record


def _many[T](raw: object, parse: Callable[[object], T], limit: int = 32) -> tuple[T, ...]:
    if type(raw) is not list or len(raw) > limit:
        raise ValueError("invalid_tutorial_list")
    return tuple(parse(item) for item in raw)


def _string(raw: object) -> str:
    if type(raw) is not str:
        raise ValueError("tutorial_string_required")
    return raw


def _day(raw: object) -> date:
    literal = _string(raw)
    value = date.fromisoformat(literal)
    if value.isoformat() != literal:
        raise ValueError("invalid_tutorial_date")
    return value


def _sample(raw: Any) -> Sample:
    value = tuple(raw) if type(raw) is list else raw
    sample(value)
    return value


def _software(raw: object) -> SoftwarePin:
    row = _object(raw, ("slot", "release", "environment"))
    release = _object(row["release"], ("product", "edition", "version"))
    return SoftwarePin(row["slot"], ReleaseKey(**release), parse_environment(row["environment"]))


def _hardware(raw: object) -> HardwarePin:
    return HardwarePin(**_object(raw, ("slot", "manufacturer", "model", "revision", "firmware")))


def _rig(raw: object) -> Rig:
    row = _object(raw, ("software", "hardware"))
    return Rig(_many(row["software"], _software, 16), _many(row["hardware"], _hardware, 16))


def _leg(raw: object) -> SignalLeg:
    row = _object(raw, ("source", "sink", "protocol", "essence"))
    return SignalLeg(row["source"], row["sink"], Protocol(row["protocol"]), Essence(row["essence"]))


def _source(raw: object) -> SourcePin:
    row = _object(raw, ("key", "snapshot_sha256", "locator"))
    key = _object(row["key"], ("namespace", "identifier", "revision"))
    location = _object(row["locator"], ("kind", "anchor", "start", "end"), ("page",))
    return SourcePin(RevisionKey(**key), row["snapshot_sha256"], Locator(
        LocatorKind(location["kind"]), location["anchor"], location["start"], location["end"], location.get("page"),
    ))


def _check(raw: object) -> Checkpoint:
    row = _object(raw, ("id", "observation", "expected"), ("comparison",))
    return Checkpoint(row["id"], row["observation"], _sample(row["expected"]), Comparator(row.get("comparison", "equal")))


def _prerequisite(raw: object) -> Prerequisite:
    row = _object(raw, ("description", "check"))
    return Prerequisite(row["description"], _check(row["check"]))


def _step(raw: object) -> Step:
    row = _object(raw, ("id", "instruction", "check", "on_failure"))
    return Step(row["id"], row["instruction"], _check(row["check"]), row["on_failure"])


def _branch(raw: object) -> Branch:
    row = _object(raw, ("id", "symptom", "check", "on_match", "on_mismatch"))
    return Branch(row["id"], row["symptom"], _check(row["check"]), row["on_match"], row["on_mismatch"])


def _recovery(raw: object) -> Recovery:
    row = _object(raw, ("id", "action", "procedure", "check"))
    return Recovery(row["id"], RecoveryAction(row["action"]), row["procedure"], _check(row["check"]))


def parse_tutorial(raw: bytes) -> Tutorial:
    row = _object(_decode(raw), (
        "schema_version", "id", "revision", "title", "category", "audience", "level", "rig", "signal_path",
        "prerequisites", "steps", "branches", "recovery", "default_recovery", "sources", "written_on", "review_window",
    ), ("previous", "verified_on", "verifier"))
    if type(row["review_window"]) is not int:
        raise ValueError("invalid_review_window")
    verified = row.get("verified_on")
    return Tutorial(
        id=row["id"], revision=row["revision"], previous=row.get("previous"), title=row["title"],
        category=Category(row["category"]), audience=row["audience"], level=Level(row["level"]),
        rig=_rig(row["rig"]), signal_path=_many(row["signal_path"], _leg),
        prerequisites=_many(row["prerequisites"], _prerequisite), steps=_many(row["steps"], _step),
        branches=_many(row["branches"], _branch), recovery=_many(row["recovery"], _recovery),
        default_recovery=row["default_recovery"], sources=_many(row["sources"], _source), written_on=_day(row["written_on"]),
        verified_on=None if verified is None else _day(verified), verifier=row.get("verifier"), review_window=ReviewWindow(row["review_window"]),
    )


def parse_case(raw: bytes) -> Case:
    row = _object(_decode(raw), ("schema_version", "id", "tutorial", "revision", "observations", "outcome", "recovery", "checkpoints"))

    def observed(value: object) -> tuple[str, Sample]:
        if type(value) is not list or len(value) != 2:
            raise ValueError("invalid_tutorial_observation_pair")
        return _string(value[0]), _sample(value[1])

    return Case(row["id"], row["tutorial"], row["revision"], _many(row["observations"], observed, 128),
                Outcome(row["outcome"]), row["recovery"], _many(row["checkpoints"], _string, 128))


def load_tutorial(path: Path) -> Tutorial:
    with path.open("rb") as stream:
        return parse_tutorial(stream.read(MAX_BYTES + 1))


def pack(value: Tutorial | Case) -> bytes:
    return (canonical({"schema_version": 1, **asdict(value)}) + "\n").encode()
