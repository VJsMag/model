import argparse
import json
import sqlite3
import sys
from pathlib import Path
from .contracts import ContractError, records


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vjsmag")
    sub = parser.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser("doctor")
    doctor.add_argument("--offline", action="store_true", required=True)
    sub.add_parser("demo")
    check = sub.add_parser("validate")
    check.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if args.command == "doctor":
        with sqlite3.connect(":memory:") as db:
            try:
                db.execute("CREATE VIRTUAL TABLE probe USING fts5(body)")
            except sqlite3.Error:
                print(json.dumps({"offline": True, "fts5": False}))
                return 1
        print(json.dumps({"offline": True, "fts5": True, "python": sys.version.split()[0],
                          "weights_required": False, "hosted_inference": False}))
        return 0
    if args.command == "demo":
        from .demo import synthetic_demo
        print(json.dumps(synthetic_demo()))
        return 0
    try:
        count = sum(1 for _ in records(args.file))
    except (ContractError, OSError) as exc:
        print(json.dumps({"error": str(exc) if isinstance(exc, ContractError) else "file_error"}))
        return 1
    print(json.dumps({"valid_records": count}))
    return 0
