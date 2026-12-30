import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from vjsmag.contracts import ContractError, confined, records, validate
from vjsmag.policy import Grant, decide
from vjsmag.evidence import Evidence, Claim, Review, verdict

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Foundation(unittest.TestCase):
    def test_strict_envelope(self):
        record = dict(id="1", kind="candidate", schema_version=1, source_ref="s", revision="r",
                      access="internal", rights="unknown", review="pending", test_status="not_executed", payload={})
        self.assertEqual(validate(record), record)
        for field in ("rights", "review", "access", "test_status"):
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate({k:v for k,v in record.items() if k != field})
        with self.assertRaises(ContractError):
            validate(dict(record, schema_version=True))

    def test_path_and_bad_utf8(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with self.assertRaises(ContractError):
                confined(root, "../escape")
            (root / "link").symlink_to("/tmp")
            with self.assertRaises(ContractError):
                confined(root, "link/x")
            file = root / "bad.jsonl"
            file.write_bytes(bytes([255]))
            with self.assertRaises(ContractError):
                list(records(file))

    def test_policy_denies_unknown_and_external(self):
        g = Grant("s", "r", "fixture", "editor", "research", "retrieve", NOW + timedelta(days=1), True)
        context = dict(source_ref="s", revision="r", access="restricted", principal="fixture", role="editor",
                       purpose="research", action="retrieve", destination="local", now=NOW)
        self.assertFalse(decide(**context).allowed)
        self.assertTrue(decide(**context, grants=(g,)).allowed)
        for change in (dict(destination="hosted"), dict(revoked=True), dict(revision="changed"),
                       dict(action="publish"), dict(now=NOW+timedelta(days=2))):
            self.assertFalse(decide(**(context | change), grants=(g,)).allowed)

    def test_evidence_revision_conflict_and_revoke(self):
        a = Evidence("s", "r", "line 1", "synthetic", "public", "1")
        b = Evidence("s", "r", "line 2", "different", "public", "1")
        self.assertNotEqual(a.id, b.id)
        c = Claim("c", "synthetic", "fact", "1")
        rs = (Review(c.digest, a.id, a.revision, "supported", "fixture"),)
        self.assertEqual(verdict(c, {a.id:a}, rs)[0], "supported")
        self.assertEqual(verdict(c, {a.id:a}, rs, frozenset({"s"}))[0], "insufficient_evidence")
        self.assertEqual(verdict(c, {a.id:a,b.id:b}, rs + (Review(c.digest,b.id,b.revision,"contradicted","fixture"),))[0], "conflict")
