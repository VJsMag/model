"""Contract tests written against a synthetic Drive and private temporary storage."""

from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from vjsmag.drive import Item
from vjsmag.drive_extract import extract
from vjsmag.drive_isolation import IsolationUnavailable
from vjsmag.drive_staging import Approval, Expected, External, Manifest, Staging
from vjsmag.drive_api import DriveChanged, DriveUnavailable

CSV = "text/csv"
FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
REGISTER = b"Record ID,Evidence ID,Test status,Rights\nunique-1,EV-001,executed,granted\n"


class FakeDrive:
    root = "synthetic-root"

    def __init__(self):
        folder = Item("synthetic-folder", self.root, "1", "fixture folder", FOLDER)
        shortcut = Item("synthetic-link", self.root, "1", "fixture link", SHORTCUT, True)
        file = Item("synthetic-file", folder.id, "1", "fixture register", CSV)
        self.file = file
        self.route = {
            ((), None): ([folder], "resume"),
            ((), "resume"): ([shortcut], None),
            ((folder.id,), None): ([file], None),
        }
        self.calls = []
        self.downloads = []
        self.fail_page = None
        self.download_error = None
        self.root_error = None

    def verify_root(self):
        if self.root_error:
            raise self.root_error

    def list_scoped(self, chain, token):
        self.calls.append((chain, token))
        if (chain, token) == self.fail_page:
            raise DriveUnavailable("metadata_unavailable")
        return self.route[chain, token]

    def read_scoped(self, chain, item):
        self.downloads.append((chain, item))
        if self.download_error:
            raise self.download_error
        return REGISTER

    def check_scoped(self, chain, item):
        if self.download_error:
            raise self.download_error


class DriveStagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "staging"
        self.drive = FakeDrive()
        self.approval = Approval(self.drive.file.id, "1", "synthetic operator proof")
        self.expected = Expected(self.drive.file.id, "wave-01", "synthetic-researcher", "register", "researcher")
        self.plan = Manifest(
            (self.approval,), (self.expected,),
            (External("wave-01", "synthetic-role", "register", 70),),
        )

    def stage(self):
        return Staging(self.root, self.drive.root, extractor=lambda mime, raw, _: extract(mime, raw))

    def test_paginated_resume_never_follows_shortcut_or_processes_metadata(self):
        self.drive.fail_page = ((), "resume")
        with self.stage() as db:
            with self.assertRaises(DriveUnavailable):
                db.scan(self.drive)
            self.assertTrue(db.report(self.plan)["scan_pending"])
            self.assertEqual(tuple(db.iter_inventory()), ())
            self.assertEqual(self.drive.downloads, [])
        self.drive.fail_page = None
        self.drive.calls.clear()
        with self.stage() as db:
            result = db.scan(self.drive)
            self.assertEqual(result["new"], 3)
            self.assertEqual(self.drive.calls, [((), "resume"), (("synthetic-folder",), None)])
            self.assertIn(self.drive.file, tuple(db.iter_inventory()))
            self.assertEqual(db.report(self.plan)["external_reported_rows"], 70)
            self.assertEqual(db.report(self.plan)["distinct_record_ids"], 0)

    def test_repeat_or_out_of_scope_page_does_not_publish_partial_inventory(self):
        with self.stage() as db:
            db.scan(self.drive)
            self.drive.route[(), "resume"] = ([], "resume")
            with self.assertRaises(ValueError):
                db.scan(self.drive)
            self.assertEqual(db.report(self.plan)["tombstones"], 0)
            self.assertEqual(db.candidates(self.plan), ())
            self.drive.route[(), "resume"] = ([replace(self.drive.file, parent="outside")], None)
            with self.assertRaises(ValueError):
                db.scan(self.drive, restart=True)

    def test_incremental_reconciliation_and_withdrawal(self):
        with self.stage() as db:
            db.scan(self.drive)
            self.assertEqual(db.process(self.drive, Manifest())["extracted"], 0)
            self.assertEqual(db.process(self.drive, self.plan)["extracted"], 1)
            rows = db.candidates(self.plan)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["digest"], sha256(REGISTER).hexdigest())
            self.assertEqual((rows[0]["review"], rows[0]["rights"], rows[0]["test_status"]),
                             ("pending", "unknown", "not_executed"))
            self.assertEqual(rows[0]["submitted"]["Test status"], "executed")
            self.assertEqual(db.report(self.plan)["distinct_record_ids"], 1)
            self.assertEqual(db.scan(self.drive)["new"], 0)
            self.assertEqual(db.process(self.drive, self.plan)["extracted"], 0)
            self.assertEqual(len(self.drive.downloads), 1)
            self.drive.route[("synthetic-folder",), None] = ([], None)
            self.assertEqual(db.scan(self.drive)["withdrawn"], 1)
            self.assertEqual(db.candidates(self.plan), ())
            self.assertEqual(db.report(self.plan)["tombstones"], 1)

    def test_rename_keeps_digest_and_revision_change_requires_new_approval(self):
        with self.stage() as db:
            db.scan(self.drive)
            db.process(self.drive, self.plan)
            renamed = replace(self.drive.file, title="renamed fixture")
            self.drive.route[("synthetic-folder",), None] = ([renamed], None)
            db.scan(self.drive)
            self.assertEqual(db.process(self.drive, self.plan)["extracted"], 0)
            self.assertEqual(db.candidates(self.plan)[0]["title"], "renamed fixture")
            self.drive.route[("synthetic-folder",), None] = ([replace(renamed, revision="2")], None)
            self.assertEqual(db.scan(self.drive)["revised"], 1)
            self.assertEqual(db.process(self.drive, self.plan)["extracted"], 0)
            self.assertEqual(db.candidates(self.plan), ())

    def test_permission_loss_after_listing_withdraws_staged_file(self):
        with self.stage() as db:
            db.scan(self.drive)
            self.drive.download_error = DriveChanged("scope_lost")
            self.assertEqual(db.process(self.drive, self.plan)["withdrawn"], 1)
            self.assertEqual(db.candidates(self.plan), ())
            self.assertEqual(db.report(self.plan)["tombstones"], 1)

    def test_duplicate_registers_keep_separate_provenance(self):
        copy = replace(self.drive.file, id="synthetic-copy")
        self.drive.route[("synthetic-folder",), None] = ([self.drive.file, copy], None)
        plan = replace(
            self.plan, approvals=self.plan.approvals + (replace(self.approval, item_id=copy.id),),
            expected=self.plan.expected + (replace(self.expected, item_id=copy.id),),
        )
        with self.stage() as db:
            db.scan(self.drive)
            self.assertEqual(db.process(self.drive, plan)["extracted"], 2)
            result = db.report(plan)
            self.assertEqual(result["duplicate_files"], 1)
            self.assertEqual(result["duplicate_record_ids"], 1)
            self.assertEqual(result["reused_evidence_keys"], 1)
            self.assertEqual(len(db.candidates(plan)), 2)

    def test_dry_run_and_permission_loss_for_cached_records(self):
        with self.stage() as db:
            self.assertEqual(db.scan(self.drive, dry_run=True)["new"], 3)
            self.assertEqual(db.report(self.plan)["in_scope_files"], 0)
            db.scan(self.drive)
            db.process(self.drive, self.plan)
            self.drive.download_error = DriveChanged("scope_lost")
            self.assertEqual(db.process(self.drive, self.plan)["withdrawn"], 1)
            self.assertEqual(db.candidates(self.plan), ())
            self.assertEqual(len(self.drive.downloads), 1)

    def test_confirmed_root_permission_loss_purges_prior_candidates(self):
        with self.stage() as db:
            db.scan(self.drive)
            db.process(self.drive, self.plan)
            self.drive.root_error = DriveChanged("scope_lost")
            with self.assertRaises(DriveChanged):
                db.scan(self.drive)
            self.assertEqual(db.candidates(self.plan), ())
            self.assertEqual(db.report(self.plan)["tombstones"], 3)

    def test_isolation_failure_prevents_even_an_approved_download(self):
        with Staging(self.root, self.drive.root) as db:
            db.scan(self.drive)
            with patch("vjsmag.drive_staging.sandbox_command", side_effect=IsolationUnavailable("unavailable")):
                with self.assertRaises(IsolationUnavailable):
                    db.process(self.drive, self.plan)
            self.assertEqual(self.drive.downloads, [])
            self.assertEqual(db.candidates(self.plan), ())

    def test_stage_rejects_checkout_paths_and_root_rebinding(self):
        with self.stage():
            pass
        with self.assertRaisesRegex(ValueError, "staging_root_mismatch"):
            Staging(self.root, "different-root")
        checkout = self.root.parent / "synthetic-checkout"
        (checkout / ".git").mkdir(parents=True)
        (checkout / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        with self.assertRaisesRegex(ValueError, "outside_git"):
            Staging(checkout / "staging", self.drive.root)

    def test_reconciliation_of_synthetic_snapshot_and_exclusions(self):
        class FixtureDrive(FakeDrive):
            def read_scoped(self, chain, item):
                self.downloads.append((chain, item))
                if item.id == "fixture-archive":
                    result = BytesIO()
                    with ZipFile(result, "w") as bundle:
                        bundle.writestr("register.csv", registers["fixture-0"])
                    return result.getvalue()
                return registers[item.id]

        registers = {
            f"fixture-{number}": (
                "Record ID,Evidence ID,Test status\n" + "".join(
                    f"row-{number}-{index:02},EV-{index:02},executed\n" for index in range(size)
                )
            ).encode()
            for number, size in enumerate((32, 32, 31))
        }
        drive = FixtureDrive()
        files = [Item(f"fixture-{index}", drive.root, "1", "fixture", CSV) for index in range(48)]
        files.append(Item("fixture-archive", drive.root, "1", "fixture archive", "application/zip"))
        drive.route[(), None] = (files, None)
        expectations = (
            tuple(Expected(f"fixture-{index}", "wave-01", f"role-{index}", "register", "researcher")
                  for index in range(3))
            + tuple(Expected(f"fixture-{index + 3}", "wave-02", f"role-{index}", "pilot",
                             "coordinator_transcription" if index == 0 else "researcher")
                    for index in range(8))
            + (Expected(None, "wave-01", "role-4", "register", "researcher", note="missing_separate_register"),)
        )
        manifest = Manifest(
            tuple(Approval(item, "1", "synthetic proof") for item in (*registers, "fixture-archive")),
            expectations,
            tuple(External("wave-01", f"role-{index}", "register", count)
                  for index, count in enumerate((24, 23, 23)))
            + tuple(External("wave-01", f"other-{index}", "report", 36) for index in range(6)),
        )
        with self.stage() as db:
            db.scan(drive)
            db.process(drive, manifest)
            report = db.report(manifest)
            self.assertEqual(
                [report[field] for field in ("in_scope_files", "registers_extracted", "distinct_record_ids",
                                             "external_references", "external_reported_rows", "archive_loose_matches")],
                [49, 3, 95, 9, 70, 1],
            )
            self.assertEqual(sum(slot["wave"] == "wave-02" and slot["status"] == "pending"
                                 for slot in report["coverage"]), 8)
            self.assertEqual(len(drive.downloads), 4)
