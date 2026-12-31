"""Run specialist routing over an existing owner-only workstation journal and catalog."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
from typing import Never

from .decision_journal import DecisionJournal
from .expert_local import LoopbackSelector, ModelApproval
from .expert_router import Entry, JournalSource, Router
from .expert_routing import Domain, Intent, Request
from .local_runtime import LocalRoute
from .rights import Use
from .workstation_files import atomic_write, config, json_private, keys, locked, private_dir, read_private
from .workstation_store import catalog, quarantined


def _registry(path: Path, authorized: frozenset[str]) -> tuple[Entry, ...]:
    raw = json_private(path)
    if type(raw) is not list or not 1 <= len(raw) <= 1000:
        raise ValueError("invalid_expert_catalog")
    entries = []
    for item in raw:
        data = keys(item, "binding_id domain subject terms intents")
        if (data["binding_id"] not in authorized or type(data["terms"]) is not list
                or type(data["intents"]) is not list):
            raise ValueError("expert_catalog_binding_not_admitted")
        entries.append(Entry(data["binding_id"], Domain(data["domain"]), data["subject"],
                             tuple(data["terms"]), frozenset(Intent(value) for value in data["intents"])))
    return tuple(entries)


def _shared_model(path: Path) -> LoopbackSelector:
    raw = keys(json_private(path), "port model expires public_commitments")
    if type(raw["port"]) is not int or type(raw["model"]) is not str or type(raw["public_commitments"]) is not list:
        raise ValueError("invalid_expert_model_approval")
    return LoopbackSelector(LocalRoute(raw["port"], raw["model"], True),
                            ModelApproval(frozenset(raw["public_commitments"]), datetime.fromisoformat(raw["expires"])))


class _PrivateParser(argparse.ArgumentParser):
    def error(self, _message: str) -> Never:
        self.exit(2, '{"error":"invalid_expert_arguments"}\n')


def main(argv: list[str] | None = None) -> int:
    top = _PrivateParser(description=__doc__)
    top.add_argument("--root", required=True, type=Path)
    top.add_argument("--registry", required=True, type=Path)
    top.add_argument("--query-file", required=True, type=Path)
    top.add_argument("--output", required=True, type=Path)
    top.add_argument("--version")
    top.add_argument("--model-approval", type=Path)
    args = top.parse_args(argv)
    try:
        root = private_dir(args.root)
        request = Request(read_private(args.query_file, 1024).decode().strip(), args.version)
        with locked(root):
            if quarantined(root):
                raise PermissionError("restored_workstation_requires_reconciliation")
            selected = config(json_private(root / "config.json"))
            authorized = frozenset(catalog(json_private(root / "catalog.json")))
            router = Router(_registry(args.registry, authorized))
            selector = _shared_model(args.model_approval) if args.model_approval else None
            with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
                source = JournalSource(journal, selected.scope(Use.INDEX), selected.scope(Use.VIEW))
                result = router.respond(request, source, selector=selector)
            atomic_write(args.output, asdict(result))
    except (OSError, sqlite3.Error, ValueError, UnicodeError, KeyError, TypeError, RecursionError):
        print('{"error":"expert_input_or_environment_unavailable"}', file=sys.stderr)
        return 2
    print(json.dumps({"status": result.status, "sections": len(result.sections), "model_selections": result.model_selections}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
