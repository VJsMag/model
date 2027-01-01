"""Offline local workstation administration and human review workflow."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import Never, cast

from .decision_journal import DecisionJournal, EvidenceBinding
from .lineage import RevisionKey
from .multimodal_index import MAX_BYTES, embedding_bases, manifest, rebuild as rebuild_multimodal, review as review_multimodal
from .multimodal_rank import query as multimodal_query
from .multimodal_types import observation
from .rights import RightsScope, Use
from .workstation_files import (
    atomic_write, config, create_private, digest_value, keys, json_private, locked, private_dir, read_private,
)
from .workstation_runtime import CONTEXTS, KV_BLOCK_BYTES, Tuning, compatible, hardware, plan, python_ready
from .workstation_store import (
    IndexUnavailable, backup, catalog, citations, draft_queue, index_status, initialize, quarantined,
    queue_draft, rebuild, reconcile, render_draft, restore, search,
)


def diagnostic(*, profile: str, root: Path | None = None, native: Path | None = None) -> dict:
    host = hardware()
    fts = True
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(body)")
            db.execute("INSERT INTO probe VALUES ('offline probe')")
            fts = db.execute("SELECT COUNT(*) FROM probe WHERE probe MATCH 'offline'").fetchone()[0] == 1
    except sqlite3.Error:
        fts = False
    native_status = "not_installed"
    if native is not None:
        try:
            checked = subprocess.run([str(native), "--self-test"], timeout=4, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            native_status = "verified" if checked.returncode == 0 else "unavailable"
        except (OSError, subprocess.SubprocessError):
            native_status = "unavailable"
    return {"python_3_12": python_ready(), "sqlite": sqlite3.sqlite_version, "fts5": fts, "profile": profile,
            "profile_compatible": compatible(profile, host),
            "hardware": {key: value for key, value in asdict(host).items() if key != "cuda_selector"},
            "native": native_status,
            "quarantined": quarantined(root) if root is not None else False, "loopback_only": True}


def status_server(port: int, snapshot: dict) -> HTTPServer:
    class Status(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, _format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            address = cast(HTTPServer, self.server).server_port
            if self.path != "/health" or self.headers.get("Host") != f"127.0.0.1:{address}":
                self.send_error(404)
                return
            body = json.dumps(snapshot, sort_keys=True).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class QuietServer(HTTPServer):
        def handle_error(self, _request: object, _client_address: object) -> None:
            pass

    return QuietServer(("127.0.0.1", port), Status)


def _parser() -> argparse.ArgumentParser:
    class PrivateParser(argparse.ArgumentParser):
        def error(self, _message: str) -> Never:
            self.exit(2, '{"error":"invalid_workstation_arguments"}\n')

    parser = PrivateParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("init")
    new.add_argument("--config", type=Path, required=True)
    new.add_argument("--approved-journal", type=Path)
    new.add_argument("--journal-sha256")
    for command in ("doctor", "recover-index", "draft-list", "serve-status"):
        commands.add_parser(command)
    bind = commands.add_parser("bind")
    bind.add_argument("--approval", type=Path, required=True)
    load = commands.add_parser("load")
    load.add_argument("--catalog", type=Path, required=True)
    find = commands.add_parser("search")
    find.add_argument("--query-file", type=Path, required=True)
    find.add_argument("--output", type=Path, required=True)
    find.add_argument("--limit", type=int, default=5)
    for name in ("citation", "draft"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--selection", type=Path, required=True)
        if name == "citation":
            cmd.add_argument("--output", type=Path, required=True)
    view = commands.add_parser("draft-view")
    view.add_argument("--id", required=True)
    view.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("runtime-plan")
    verify.add_argument("--manifest", type=Path, required=True)
    verify.add_argument("--command-output", type=Path)
    verify.add_argument("--minimum-context", choices=CONTEXTS, type=int)
    verify.add_argument("--allow-cpu-fallback", action="store_true")
    verify.add_argument("--kv-cache", choices=KV_BLOCK_BYTES)
    verify.add_argument("--no-mmap", action="store_true")
    save = commands.add_parser("backup")
    save.add_argument("archive", type=Path)
    recover = commands.add_parser("restore")
    recover.add_argument("archive", type=Path)
    recover.add_argument("--manifest-sha256", required=True)
    current = commands.add_parser("reconcile")
    current.add_argument("--current-journal", type=Path, required=True)
    current.add_argument("--journal-sha256", required=True)
    admit = commands.add_parser("multimodal-admit")
    admit.add_argument("--approval", type=Path, required=True)
    withdraw = commands.add_parser("multimodal-withdraw")
    withdraw.add_argument("--withdrawal", type=Path, required=True)
    multimodal_load = commands.add_parser("multimodal-load")
    multimodal_load.add_argument("--catalog", type=Path, required=True)
    multimodal_load.add_argument("--byte-budget", type=int, default=MAX_BYTES)
    embed = commands.add_parser("multimodal-embedding-bases")
    embed.add_argument("--selection", type=Path, required=True)
    embed.add_argument("--output", type=Path, required=True)
    multimodal_find = commands.add_parser("multimodal-search")
    multimodal_find.add_argument("--query-file", type=Path, required=True)
    multimodal_find.add_argument("--output", type=Path, required=True)
    commands.add_parser("multimodal-purge")
    return parser


def _operation(args: argparse.Namespace, native: Path | None) -> tuple[dict, int]:
    command, root = args.command, args.root
    if command == "init":
        with locked(create_private(root)):
            initialize(root, json_private(args.config), args.approved_journal, args.journal_sha256)
        return {"status": "initialized"}, 0
    if command == "restore":
        restore(args.archive, root, args.manifest_sha256)
        return {"status": "restored_quarantined"}, 0
    root = private_dir(root)
    if command == "serve-status":
        with locked(root):
            selected = config(json_private(root / "config.json"))
            state = diagnostic(profile=selected.profile, root=root, native=native)
            state["index"] = index_status(root, selected)
        # Expose only diagnostics. No corpus, review queue, inference, or arbitrary query API.
        with status_server(selected.status_port, state) as server:
            server.serve_forever()
        return {"status": "stopped"}, 0

    with locked(root):
        selected = config(json_private(root / "config.json"))
        if command == "doctor":
            state = diagnostic(profile=selected.profile, root=root, native=native)
            state["index"] = index_status(root, selected)
            ok = (state["fts5"] and state["python_3_12"] and state["profile_compatible"]
                  and state["index"] in {"not_built", "ready"} and state["native"] != "unavailable")
            return state, 0 if ok else 4
        if command == "reconcile":
            reconcile(root, args.current_journal, args.journal_sha256)
            return {"status": "reconciled", "rebuild_required": True}, 0
        if quarantined(root):
            raise PermissionError("restored_workstation_requires_reconciliation")
        if command in {"multimodal-admit", "multimodal-withdraw", "multimodal-load", "multimodal-search",
                       "multimodal-purge", "multimodal-embedding-bases"}:
            scope = RightsScope(Use.INDEX, selected.territory, "multimodal-index", selected.purpose, selected.article)
            with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
                if command == "multimodal-admit":
                    approval = keys(json_private(args.approval), "observation reason")
                    identifier = journal.add_observation(observation(approval["observation"]),
                                                         reviewer=selected.operator, reason=approval["reason"])
                    return {"observation_id": identifier}, 0
                if command == "multimodal-withdraw":
                    withdrawal = keys(json_private(args.withdrawal), "key reason")
                    key = RevisionKey(**keys(withdrawal["key"], "namespace identifier revision"))
                    journal.withdraw_observation(key, reviewer=selected.operator, reason=withdrawal["reason"])
                    return {"status": "withdrawn"}, 0
                if command == "multimodal-load":
                    entries = manifest(json_private(args.catalog))
                    return rebuild_multimodal(root, journal, scope, selected.operator, entries, byte_budget=args.byte_budget), 0
                if command == "multimodal-embedding-bases":
                    return {"embedding_bases": embedding_bases(journal, scope, manifest(json_private(args.selection)), args.output)}, 0
                if command == "multimodal-search":
                    request = multimodal_query(json_private(args.query_file))
                    return review_multimodal(root, journal, scope, selected.operator, request=request, output=args.output), 0
                return review_multimodal(root, journal, scope, selected.operator), 0
        if command == "runtime-plan":
            tuning = Tuning(args.minimum_context, args.allow_cpu_fallback, args.kv_cache, not args.no_mmap)
            proposed = plan(selected.profile, hardware(), json_private(args.manifest), tuning=tuning)
            if args.command_output is not None and proposed.ready:
                atomic_write(args.command_output, {"argv": proposed.argv, "environment": proposed.environment})
            return proposed.diagnostic(), 0 if proposed.ready else 4
        if command == "bind":
            row = keys(json_private(args.approval), "claim evidence_id component")
            binding = EvidenceBinding(RevisionKey(**keys(row["claim"], "namespace identifier revision")),
                                      digest_value(row["evidence_id"]),
                                      RevisionKey(**keys(row["component"], "namespace identifier revision")))
            with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
                binding_id = journal.bind_evidence(binding, reviewer=selected.operator)
            return {"binding_id": binding_id}, 0
        if command in {"load", "recover-index"}:
            ids = catalog(json_private(args.catalog if command == "load" else root / "catalog.json"))
            return {"indexed_bindings": rebuild(root, selected, ids, save_catalog=command == "load")}, 0
        if command == "search":
            hits = search(root, selected, read_private(args.query_file, 1024).decode().strip(), args.output, limit=args.limit)
            return {"matches": hits}, 0
        if command == "citation":
            return {"citations": citations(root, selected, catalog(json_private(args.selection)), args.output)}, 0
        if command == "draft":
            return {"draft_id": queue_draft(root, selected, catalog(json_private(args.selection)))}, 0
        if command == "draft-list":
            return {"draft_ids": draft_queue(root)}, 0
        if command == "draft-view":
            return {"review_sections": render_draft(root, selected, args.id, args.output)}, 0
        return {"manifest_sha256": backup(root, args.archive)}, 0


def main(argv: list[str] | None = None, *, native: Path | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result, status = _operation(args, native)
    except KeyboardInterrupt:
        return 130
    except IndexUnavailable:
        print('{"error":"index_unavailable_run_recover_index"}', file=sys.stderr)
        return 4
    except PermissionError:
        print('{"error":"permission_denied_or_reconciliation_required"}', file=sys.stderr)
        return 3
    except BlockingIOError:
        print('{"error":"workstation_busy"}', file=sys.stderr)
        return 4
    except (OSError, ValueError, UnicodeError, RecursionError, KeyError, TypeError, sqlite3.Error):
        print('{"error":"invalid_or_unavailable_workstation_input"}', file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
