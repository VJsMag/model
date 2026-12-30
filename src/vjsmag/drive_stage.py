"""Private staging CLI. Standard output contains aggregate counts only."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Never

from .drive_api import DriveMetadata
from .drive_isolation import IsolationUnavailable
from .drive_staging import Manifest, Staging, load_manifest


class PrivateParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(2, '{"error":"invalid_command"}\n')


def _options(argv: list[str] | None) -> argparse.Namespace:
    parser = PrivateParser(prog="python -m vjsmag.drive_stage")
    parser.add_argument("--stage", required=True, type=Path)
    parser.add_argument("--manifest", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("scan", help="discover metadata and resume partial listings")
    scan.add_argument("--restart", action="store_true")
    scan.add_argument("--dry-run", action="store_true")
    process = commands.add_parser("process", help="extract explicitly approved revisions in isolation")
    process.add_argument("--limit", type=int, default=100)
    report = commands.add_parser("report", help="summarize the private reconciliation")
    report.add_argument("--write-private", action="store_true")
    return parser.parse_args(argv)


def _write_report(path: Path, result: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path, prefix=".report-", delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(result, file, ensure_ascii=False, indent=2, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            file.close()
            os.replace(temporary, path / "reconciliation.json")
        finally:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    options = _options(argv)
    root = os.environ.get("VJSMAG_DRIVE_ROOT")
    token = os.environ.get("VJSMAG_DRIVE_ACCESS_TOKEN")
    if not root or options.command != "report" and not token:
        print('{"error":"private_drive_configuration_missing"}', file=sys.stderr)
        return 2
    try:
        plan = load_manifest(options.manifest) if options.manifest else Manifest()
        with Staging(options.stage, root) as staging:
            if options.command == "report":
                result = staging.report(plan)
                if options.write_private:
                    _write_report(staging.path, result)
                result = {key: value for key, value in result.items() if key not in {"coverage", "external_coverage"}}
            else:
                assert token is not None
                drive = DriveMetadata(token, root)
                if options.command == "scan":
                    result = staging.scan(drive, restart=options.restart, dry_run=options.dry_run)
                else:
                    result = staging.process(drive, plan, limit=options.limit)
        print(json.dumps(result, sort_keys=True))
    except IsolationUnavailable:
        print('{"error":"extractor_isolation_unavailable"}', file=sys.stderr)
        return 3
    except (OSError, sqlite3.Error, ValueError):
        print('{"error":"staging_operation_failed"}', file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
