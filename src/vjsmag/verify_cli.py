"""Verify an owner-only structured request using an admitted workstation catalog."""

import argparse
from dataclasses import is_dataclass
from enum import StrEnum
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any, Never

from .rights import Use
from .verification import Binding, JournalSource, Verifier
from .verification_types import EvidenceKey, Quantity, parse_request, wire
from .workstation_files import atomic_write, config, json_private, keys, locked, private_dir
from .workstation_store import catalog, quarantined
from .decision_journal import DecisionJournal


def json_record(value: Any) -> Any:
    if isinstance(value, Quantity):
        return wire(value)
    if is_dataclass(value) and not isinstance(value, type):
        # Descend before converting quantities, because asdict alone loses their unit-aware encoding.
        result = vars(value)
        return {key: json_record(item) for key, item in result.items()}
    if type(value) is tuple:
        return [json_record(item) for item in value]
    if isinstance(value, StrEnum):
        return value.value
    return value


class _Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> Never:
        self.exit(2, '{"error":"invalid_verification_arguments"}\n')


def _bindings(raw: Any, allowed: frozenset[str]) -> tuple[Binding, ...]:
    if type(raw) is not list or len(raw) > 4000:
        raise ValueError("invalid_verification_catalog")
    slots = []
    for value in raw:
        item = keys(value, "key binding_id")
        if item["binding_id"] not in allowed:
            raise ValueError("binding_not_admitted")
        slots.append(Binding(EvidenceKey(**keys(item["key"], "subject revision field")), item["binding_id"]))
    return tuple(slots)


def main(argv: list[str] | None = None) -> int:
    top = _Parser(description=__doc__)
    top.add_argument("--root", required=True, type=Path)
    top.add_argument("--registry", required=True, type=Path)
    top.add_argument("--request", required=True, type=Path)
    top.add_argument("--output", required=True, type=Path)
    args = top.parse_args(argv)
    try:
        root = private_dir(args.root)
        request = parse_request(json_private(args.request))
        with locked(root):
            if quarantined(root):
                raise PermissionError("restored_workstation_requires_reconciliation")
            selected = config(json_private(root / "config.json"))
            admitted = frozenset(catalog(json_private(root / "catalog.json")))
            bindings = _bindings(json_private(args.registry), admitted)
            with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
                source = JournalSource(journal, selected.scope(Use.INDEX), selected.scope(Use.VIEW))
                report = Verifier(bindings, source).answer(request)
            atomic_write(args.output, json_record(report))
    except (OSError, sqlite3.Error, ValueError, UnicodeError, KeyError, TypeError, RecursionError):
        print('{"error":"verification_input_or_environment_unavailable"}', file=sys.stderr)
        return 2
    print(json.dumps({"status": report.status, "code": report.decision.code, "passes": report.verification_passes}))
    return 0 if report.status == "verified_candidate" else 3


if __name__ == "__main__":
    raise SystemExit(main())
