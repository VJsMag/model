import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from vjsmag.cli import ExitStatus, main
from vjsmag.contracts import ContractError, bounded_text, records, validate

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
VALID_RECORD = json.loads((FIXTURES / "envelopes.jsonl").read_text(encoding="utf-8").splitlines()[0])


def invoke(*args, seed="0"):
    return subprocess.run(
        [sys.executable, "-m", "vjsmag", *args],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONHASHSEED": seed},
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


class OfflineInterface(unittest.TestCase):
    def test_replays_fixture_and_demo_across_hash_seeds(self):
        for args, expected in (
            (("validate", "--data-root", str(FIXTURES), "envelopes.jsonl"), {"valid_records": 2}),
            (("demo",), {
                "synthetic": True,
                "initial_status": "extractive_candidate",
                "citation_count": 1,
                "revoked_status": "denied",
                "revoked_retrieval_count": 0,
                "hosted_status": "denied",
            }),
        ):
            with self.subTest(command=args[0]):
                first, second = (invoke(*args, seed=seed) for seed in ("11", "29"))
                self.assertEqual((first.returncode, second.returncode), (0, 0))
                self.assertEqual((first.stderr, second.stderr), ("", ""))
                self.assertEqual(first.stdout, second.stdout)
                self.assertEqual(json.loads(first.stdout), expected)

    def test_line_failures_do_not_print_record_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.jsonl"
            valid_line = json.dumps(VALID_RECORD).encode() + b"\r\n"
            missing_review = dict(VALID_RECORD)
            del missing_review["review"]
            examples = [
                (json.dumps(missing_review).encode(), "missing_field", "review"),
                (json.dumps(dict(VALID_RECORD, schema_version=2)).encode(), "unsupported_version",
                 "schema_version"),
                (json.dumps(dict(VALID_RECORD, schema_version=1.0)).encode(), "invalid_type",
                 "schema_version"),
                (b'{"private-marker":1,"private-marker":2}', "invalid_jsonl", None),
                (b'{"payload":{"key":1,"key":2}}', "invalid_jsonl", None),
                (b'{"payload":NaN}', "invalid_jsonl", None),
                (b"\n", "invalid_jsonl", None),
                (b"\xff", "invalid_utf8", None),
                (b" " * 1_048_577, "record_size", None),
            ]
            for bad, code, field in examples:
                with self.subTest(code=code, field=field):
                    path.write_bytes(valid_line + bad)
                    output = invoke("validate", str(path))
                    expected = {"line": 2, "error": code}
                    if field is not None:
                        expected["field"] = field
                    self.assertEqual(output.returncode, ExitStatus.INVALID_INPUT)
                    self.assertEqual(output.stdout, "")
                    self.assertEqual(json.loads(output.stderr), expected)
            path.write_bytes(valid_line + json.dumps(VALID_RECORD).encode())
            self.assertEqual(len(list(records(path))), 2)

    def test_root_refuses_unsafe_paths_and_non_regular_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "out").symlink_to(root.parent, target_is_directory=True)
            (root / "loop").symlink_to(root / "loop")
            for name in ("../escape", "/abs", "C:/escape", "..\\escape", "out/file", "loop"):
                with self.subTest(name=name):
                    result = invoke("validate", "--data-root", directory, name)
                    self.assertEqual(result.returncode, ExitStatus.FILE_ERROR)
                    self.assertEqual(json.loads(result.stderr), {"error": "outside_root"})
            for name in ("missing.jsonl", directory):
                result = invoke("validate", name)
                self.assertEqual(result.returncode, ExitStatus.FILE_ERROR)
                self.assertEqual(json.loads(result.stderr), {"error": "file_error"})

    def test_doctor_and_usage_codes(self):
        result = invoke("doctor", "--offline")
        self.assertEqual(result.returncode, 0)
        self.assertTrue(json.loads(result.stdout)["fts5"])
        self.assertEqual(invoke("doctor").returncode, ExitStatus.USAGE)
        with (
            patch("vjsmag.cli.sqlite3.connect", side_effect=sqlite3.Error),
            redirect_stdout(StringIO()) as output,
            redirect_stderr(StringIO()) as error,
        ):
            self.assertEqual(main(["doctor", "--offline"]), ExitStatus.FTS5_UNAVAILABLE)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(json.loads(error.getvalue())["error"], "fts5_unavailable")

    def test_matches_native_boundary_vectors(self):
        path = ROOT / "native" / "tests" / "fixtures" / "bounded-text.tsv"
        for row in path.read_text().splitlines():
            limit, encoded, status = row.split("\t")
            raw = bytes.fromhex(encoded)
            with self.subTest(row=row):
                if status == "ok":
                    self.assertEqual(bounded_text(raw, int(limit)).encode(), raw)
                else:
                    with self.assertRaises(ContractError) as raised:
                        bounded_text(raw, int(limit))
                    self.assertEqual(raised.exception.code, status)


def test_draft_2020_12_schema_matches_envelope():
    import pytest
    from jsonschema import Draft202012Validator

    schema = json.loads((ROOT / "contracts" / "envelope.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    assert validator.is_valid(VALID_RECORD)
    assert validate(VALID_RECORD) == VALID_RECORD
    for field in VALID_RECORD:
        invalid = {name: value for name, value in VALID_RECORD.items() if name != field}
        assert not validator.is_valid(invalid)
        with pytest.raises(ContractError) as raised:
            validate(invalid)
        assert raised.value.field == field
    for field, value in (
        ("schema_version", 2), ("schema_version", True), ("id", "\u00a0"),
        ("access", "publicly"), ("payload", []), ("extra", True),
    ):
        invalid = VALID_RECORD | {field: value}
        assert not validator.is_valid(invalid)
        with pytest.raises(ContractError):
            validate(invalid)
