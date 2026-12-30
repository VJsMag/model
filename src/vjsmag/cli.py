"""Offline developer commands. Machine-readable failures go to stderr."""

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from enum import IntEnum
from pathlib import Path

from .contracts import ContractCode, ContractError, confined, records


class ExitStatus(IntEnum):
    OK = 0
    INVALID_INPUT = 1
    USAGE = 2
    FILE_ERROR = 3
    FTS5_UNAVAILABLE = 4


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vjsmag")
    sub = parser.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser("doctor", help="probe the offline prerequisites")
    doctor.add_argument("--offline", action="store_true", required=True)
    sub.add_parser("demo", help="run the synthetic offline pilot")
    check = sub.add_parser("validate", help="validate a UTF-8 envelope JSONL file")
    check.add_argument("file", help="input file, relative to --data-root when supplied")
    check.add_argument("--data-root", type=Path, help="trusted local directory for the input")
    args = parser.parse_args(argv)

    if args.command == "doctor":
        try:
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute("CREATE VIRTUAL TABLE probe USING fts5(body)")
        except sqlite3.Error:
            print(json.dumps({"error": "fts5_unavailable", "offline": True}), file=sys.stderr)
            return ExitStatus.FTS5_UNAVAILABLE
        print(json.dumps({
            "offline": True, "fts5": True, "python": sys.version.split()[0],
            "weights_required": False, "hosted_inference": False,
        }))
        return ExitStatus.OK
    if args.command == "demo":
        from .demo import synthetic_demo

        try:
            output = synthetic_demo()
        except sqlite3.Error:
            print(json.dumps({"error": "fts5_unavailable", "offline": True}), file=sys.stderr)
            return ExitStatus.FTS5_UNAVAILABLE
        print(json.dumps(output))
        return ExitStatus.OK
    try:
        path = confined(args.data_root, args.file) if args.data_root else Path(args.file)
        count = sum(1 for _ in records(path))
    except ContractError as error:
        failure: dict[str, str | int] = {"error": error.code.value}
        if error.field is not None:
            failure["field"] = error.field
        if error.line is not None:
            failure["line"] = error.line
        print(json.dumps(failure), file=sys.stderr)
        if error.code == ContractCode.OUTSIDE_ROOT:
            return ExitStatus.FILE_ERROR
        return ExitStatus.INVALID_INPUT
    except (OSError, ValueError):
        print(json.dumps({"error": "file_error"}), file=sys.stderr)
        return ExitStatus.FILE_ERROR
    print(json.dumps({"valid_records": count}))
    return ExitStatus.OK
