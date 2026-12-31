"""One-shot private replay of local editorial monitoring files."""

import argparse
from dataclasses import asdict
from datetime import date, datetime
import json
from pathlib import Path
from typing import Any

from .commissioning import Audience, CalendarSlot, DeskRole, Format, Kind, Premise, Proposal, SlotState
from .desk_monitor import (
    MAX_CAPTURES, Capture, CaptureStatus, Conflict, EventDates, GuidePin, Item, Region, SourceRole, SourceRule,
    Target, Topic, replay,
)

MAX_BYTES = 16 * 1024 * 1024


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("duplicate_desk_json_key")
    return values


def _read(path: Path) -> dict[str, Any]:
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("desk_json_file_too_large")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except (ValueError, RecursionError):
        raise ValueError("invalid_desk_json") from None
    if type(value) is not dict or type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise ValueError("invalid_desk_json_version")
    return value


def _array(raw: object, limit: int = MAX_CAPTURES) -> list:
    if type(raw) is not list or len(raw) > limit:
        raise ValueError("invalid_desk_json_array")
    return raw


def _field(data: dict[str, Any], key: str, *, prior_report: bool = False) -> list:
    names = {"schema_version", key}
    if prior_report:
        names.update({"on", "active", "changes", "leads", "excluded"})
    if set(data) != names:
        raise ValueError("invalid_desk_json_fields")
    return _array(data[key])


def _day(raw: str) -> date:
    result = date.fromisoformat(raw)
    if raw != result.isoformat():
        raise ValueError("invalid_desk_json_date")
    return result


def _optional_date(raw: str | None) -> date | None:
    return None if raw is None else _day(raw)


def _target(*, topic: str, **fields: Any) -> Target:
    return Target(topic=Topic(topic), **fields)


def _dates(*, start: str, end: str) -> EventDates:
    return EventDates(_day(start), _day(end))


def _conflicts(raw: object) -> tuple[Conflict, ...]:
    return tuple(Conflict(item) for item in _array(raw, len(Conflict)))


def _item(*, target: dict, region: str, dates: dict | None = None, **fields: Any) -> Item:
    return Item(target=_target(**target), region=Region(region), dates=None if dates is None else _dates(**dates), **fields)


def _capture(
    *, observed_at: str, status: str, published_on: str | None = None, items: list | None = None,
    conflicts: list | None = None, **fields: Any,
) -> Capture:
    return Capture(observed_at=datetime.fromisoformat(observed_at), status=CaptureStatus(status),
                   published_on=_optional_date(published_on), items=() if items is None else tuple(
                       _item(**item) for item in _array(items, 128)
                   ), conflicts=() if conflicts is None else _conflicts(conflicts), **fields)


def _rule(
    *, role: str, valid_from: str, expires_on: str | None = None, conflicts: list | None = None, **fields: Any,
) -> SourceRule:
    return SourceRule(role=SourceRole(role), valid_from=_day(valid_from), expires_on=_optional_date(expires_on),
                      conflicts=() if conflicts is None else _conflicts(conflicts), **fields)


def _slot(*, proposed_for: str, state: str, contributor_role: str, **fields: Any) -> CalendarSlot:
    return CalendarSlot(proposed_for=_day(proposed_for), state=SlotState(state),
                        contributor_role=DeskRole(contributor_role), **fields)


def _premise(*, target: dict, kind: str, dates: dict | None = None, **fields: Any) -> Premise:
    return Premise(target=_target(**target), kind=Kind(kind), dates=None if dates is None else _dates(**dates), **fields)


def _proposal(*, target: dict, format: str, audience: str, region: str, premises: list, conflicts: list | None = None,
              proposed_for: str | None = None, **fields: Any) -> Proposal:
    return Proposal(target=_target(**target), format=Format(format), audience=Audience(audience), region=Region(region),
                    premises=tuple(_premise(**row) for row in _array(premises, 6)),
                    conflicts=() if conflicts is None else _conflicts(conflicts),
                    proposed_for=_optional_date(proposed_for), **fields)


def load_allowlist(path: Path) -> tuple[SourceRule, ...]:
    return tuple(_rule(**row) for row in _field(_read(path), "sources"))


def load_captures(path: Path, *, previous_report: bool = False) -> tuple[Capture, ...]:
    return tuple(_capture(**row) for row in _field(_read(path), "history" if previous_report else "captures",
                                                   prior_report=previous_report))


def _guide(*, guide: str, release: dict) -> GuidePin:
    return GuidePin(guide, _target(**release))


def load_guides(path: Path) -> tuple[GuidePin, ...]:
    return tuple(_guide(**row) for row in _field(_read(path), "guides"))


def load_proposals(path: Path) -> tuple[Proposal, ...]:
    return tuple(_proposal(**row) for row in _field(_read(path), "proposals"))


def load_slots(path: Path) -> tuple[CalendarSlot, ...]:
    return tuple(_slot(**row) for row in _field(_read(path), "slots"))


def json_record(value: object) -> str:
    def scalar(item: object) -> str:
        if isinstance(item, (datetime, date)):
            return item.isoformat()
        raise TypeError("invalid_desk_json_scalar")

    return json.dumps(value, default=scalar, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allowlist", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--guides", type=Path)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args(argv)
    try:
        result = replay(
            () if args.previous is None else load_captures(args.previous, previous_report=True),
            load_captures(args.input), load_allowlist(args.allowlist), now=datetime.fromisoformat(args.as_of),
            guides=() if args.guides is None else load_guides(args.guides),
        )
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        parser.exit(2, "desk_replay_input_invalid\n")
    print(json_record({"schema_version": 1, **asdict(result)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
