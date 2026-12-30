"""Offline inspection of coverage and candidate release changes."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .software import ReleaseKey
from .software_coverage import COVERAGE
from .software_import import load_catalog, load_environment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vjsmag.software_cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("coverage")
    validate = commands.add_parser("validate")
    validate.add_argument("catalog", type=Path)
    diff = commands.add_parser("diff")
    diff.add_argument("catalog", type=Path)
    diff.add_argument("product")
    diff.add_argument("edition")
    diff.add_argument("old")
    diff.add_argument("new")
    diff.add_argument("environment", type=Path)
    args = parser.parse_args(argv)
    result: object
    try:
        if args.command == "coverage":
            result = [asdict(item) for item in COVERAGE]
        else:
            catalog = load_catalog(args.catalog)
            result = {"valid": True, "reviewed": False}
            if args.command == "diff":
                previous = ReleaseKey(args.product, args.edition, args.old)
                current = ReleaseKey(args.product, args.edition, args.new)
                environment = load_environment(args.environment)
                result = {"reviewed": False, "changes": [asdict(item) for item in catalog.diff(previous, current, environment)]}
    except (OSError, ValueError, TypeError):
        print('{"error":"invalid_software_input_or_scope"}', file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
