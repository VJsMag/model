"""CLI for pinned website diagnostics, local preview validation and repair history."""

import argparse
from dataclasses import asdict
from datetime import date, datetime
import json
from pathlib import Path
import shutil
import sqlite3
import sys

from .publishing_fixtures import create_fixture
from .publishing_graph import changed_paths, scan
from .publishing_preview import html_diff, load_manifest, validate
from .repair_history import RepairHistory, decode


def _json(value: object) -> str:
    def scalar(item: object) -> str:
        if isinstance(item, (datetime, date)):
            return item.isoformat()
        raise TypeError("not_json_serializable")

    return json.dumps(value, default=scalar, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)


def _commands() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("audit", "preflight"):
        command = commands.add_parser(name)
        command.add_argument("repo", type=Path)
        command.add_argument("--sha", required=True)
        if name == "audit":
            command.add_argument("--previous")
            command.add_argument("--trace")
            command.add_argument("--reverse", action="store_true")
    fixture = commands.add_parser("fixture")
    fixture.add_argument("destination", type=Path)
    fixture.add_argument("--bad", action="store_true")
    check = commands.add_parser("validate")
    check.add_argument("site", type=Path)
    check.add_argument("manifest", type=Path)
    check.add_argument("--repo", type=Path)
    comparison = commands.add_parser("diff")
    comparison.add_argument("before", type=Path)
    comparison.add_argument("after", type=Path)
    comparison.add_argument("--output", required=True, type=Path)
    repair = commands.add_parser("repair")
    repair.add_argument("journal", type=Path)
    sub = repair.add_subparsers(dest="repair", required=True)
    add = sub.add_parser("add")
    add.add_argument("entry", type=Path)
    sub.add_parser("list")
    similar = sub.add_parser("similar")
    similar.add_argument("--sha", required=True)
    similar.add_argument("--environment", required=True)
    similar.add_argument("--signature", required=True)
    similar.add_argument("--path", action="append", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _commands()
    args = parser.parse_args(argv)
    try:
        if args.command == "fixture":
            output: object = {"manifest": str(create_fixture(args.destination, bad=args.bad)), "synthetic": True}
        elif args.command in {"audit", "preflight"}:
            previous = scan(args.repo, args.previous) if args.command == "audit" and args.previous else None
            graph = scan(args.repo, args.sha, previous=previous)
            if args.command == "preflight":
                output = {"sha": graph.sha, "ruby": shutil.which("ruby") is not None, "bundler": shutil.which("bundle") is not None,
                          "jekyll": "not_executed", "deployment": "configuration_only",
                          "evidence": [{"path": row.path, "blob": row.oid, **asdict(ref)}
                                       for row in graph.files for ref in row.refs if ref.kind in
                                       {"lock_environment", "jekyll_version", "local_build", "deployment_configuration"}]}
            elif args.trace is not None:
                edges = graph.trace(args.trace, reverse=args.reverse)
                material = {path for edge in edges for path in (edge.source, edge.target)}
                selected = [asdict(row) for row in graph.files if row.path in material]
                output = {"sha": graph.sha, "trace": [asdict(edge) for edge in edges], "files": selected}
            else:
                output = {"graph": asdict(graph), "changes": changed_paths(previous, graph) if previous else ()}
        elif args.command == "validate":
            manifest = load_manifest(args.manifest)
            source_graph = scan(args.repo, manifest.sha) if args.repo else None
            report = validate(args.site, manifest, source_graph)
            print(_json(asdict(report)))
            return int(any(item.severity == "error" for item in report.findings))
        elif args.command == "diff":
            before = validate(args.before / "site", load_manifest(args.before / "manifest.json"))
            after = validate(args.after / "site", load_manifest(args.after / "manifest.json"))
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(html_diff(before, after))
            output = {"before_sha": before.sha, "after_sha": after.sha, "preview_diff": str(args.output)}
        else:
            with RepairHistory(args.journal) as journal:
                if args.repair == "add":
                    with args.entry.open("rb") as handle:
                        raw = handle.read(16_385)
                    if len(raw) > 16_384:
                        raise ValueError("repair_input_too_large")
                    repair = decode(json.loads(raw))
                    journal.add(repair)
                    output = {"id": repair.id, "sha": repair.sha}
                elif args.repair == "list":
                    output = [asdict(item) for item in journal.records()]
                else:
                    output = [asdict(item) for item in journal.similar(sha=args.sha, environment=args.environment,
                                                                      signature=args.signature, paths=tuple(args.path))]
        print(_json(output))
    except (ValueError, KeyError, TypeError, OSError, UnicodeError, RecursionError, sqlite3.Error):
        print('{"error":"publishing_diagnostic_input_or_environment_invalid"}', file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
