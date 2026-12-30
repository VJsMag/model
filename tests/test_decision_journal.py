from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from vjsmag.decision_journal import ArtifactKind, ArtifactRevision, DecisionJournal, ReviewerRole
from vjsmag.lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord, Finding,
    Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
EDITOR = "synthetic-editor"
RIGHTS = "synthetic-rights-reviewer"
REVIEWERS = {EDITOR: frozenset({ReviewerRole.EVIDENCE}), RIGHTS: frozenset({ReviewerRole.RIGHTS})}


def key(identifier, revision="r1", namespace="synthetic"):
    return RevisionKey(namespace, identifier, revision)


def source(identifier="guide", kind=SourceKind.OFFICIAL_DOCUMENTATION):
    return SourceRevision(
        key(identifier), "https://example.invalid/synthetic-guide", kind,
        "Synthetic publisher", "a" * 64, "en", product_version="2",
    )


def evidence(src, *, row=1, external_id="EV-001", agent="agent-a", passage="Nominal value is 60."):
    return EvidenceRecord(
        EvidenceKey(src.key, "register", agent, "wave-1", row, external_id),
        Locator(LocatorKind.HEADING, "Settings / Synthetic connector", 13, 13 + len(passage)),
        passage,
    )


def claim(identifier="spec"):
    return ClaimRevision(key(identifier), "The nominal value is 60.", ClaimKind.FACT,
                         ClaimScope.TECHNICAL, product_version="2")


class JournalCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "journal"
        self.now = NOW
        self.journal = self.open_journal()
        self.addCleanup(lambda: self.journal.close())

    def open_journal(self, reviewers=REVIEWERS):
        return DecisionJournal(self.root, reviewers=reviewers, clock=lambda: self.now)

    def enroll(self, src, record):
        self.journal.add_source(src, reviewer=EDITOR)
        return self.journal.add_evidence(record, reviewer=EDITOR)

    def review(self, assertion, evidence_id, *, finding=Finding.SUPPORTS, review_id="review-1"):
        record = Review(review_id, assertion.key, evidence_id, finding, Confidence.HIGH, "Synthetic review")
        self.journal.add_review(record, reviewer=EDITOR)
        return record


class LineageTests(JournalCase):
    def test_import_key_collisions_and_unknown_dates(self):
        a = source()
        b = replace(a, key=key("guide", namespace="another-publisher"), publisher="Another synthetic publisher")
        a_record = evidence(a)
        a_id = self.enroll(a, a_record)
        b_id = self.enroll(b, evidence(b))
        reused = evidence(a, agent="agent-b")
        reused_id = self.journal.add_evidence(reused, reviewer=EDITOR)
        self.assertEqual(len({a_id, b_id, reused_id}), 3)
        self.assertEqual(self.journal.add_evidence(a_record, reviewer=EDITOR), a_id)
        with self.assertRaisesRegex(ValueError, "immutable_key"):
            self.journal.add_evidence(replace(a_record, passage="Nominal value is 61."), reviewer=EDITOR)
        with self.assertRaisesRegex(ValueError, "immutable_key"):
            self.journal.add_source(replace(a, publisher="Conflicting publisher"), reviewer=EDITOR)

        citation = self.journal.citation(a_id)
        self.assertEqual((citation.reference, citation.locator, citation.snapshot_sha256),
                         (a.reference, a_record.locator, a.snapshot_sha256))
        self.assertIsNone(self.journal.history()[0].data["record"]["published_on"])
        self.assertEqual(sum(event.kind == "evidence" for event in self.journal.history()), 3)
        with self.assertRaisesRegex(ValueError, "locator_length_mismatch"):
            replace(a_record, locator=Locator(LocatorKind.PAGE, "Printed manual", 1, 2, page=4))
        with self.assertRaisesRegex(ValueError, "invalid_locator"):
            Locator(LocatorKind.TIME, "Track 1", 50, 50)
        self.assertEqual(Locator(LocatorKind.TIME, "Track 1", 50, 90).end, 90)

    def test_synthetic_register_counts_preserve_every_reused_key(self):
        src = source()
        self.journal.add_source(src, reviewer=EDITOR)
        raw_keys = [f"EV-{number:03}" for number in range(1, 107)]
        register = raw_keys + raw_keys[:42] + raw_keys[:17]
        counts = Counter(register)
        self.assertEqual((len(register), len(counts), sum(count > 1 for count in counts.values())),
                         (165, 106, 42))
        evidence_ids = {
            self.journal.add_evidence(evidence(src, row=row, external_id=label), reviewer=EDITOR)
            for row, label in enumerate(register, start=1)
        }
        self.assertEqual(len(evidence_ids), 165)

    def test_contradictory_specifications_and_source_withdrawal(self):
        spec = source("vendor", SourceKind.MANUFACTURER)
        test = source("lab", SourceKind.REPRODUCED_TEST)
        true_result = self.enroll(spec, evidence(spec))
        counter_result = self.enroll(test, evidence(test, passage="Observed value is 59."))
        assertion = claim()
        self.journal.add_claim(assertion, reviewer=EDITOR)
        self.assertEqual(self.journal.assess_claim(assertion.key).assessment.status, "abstain")

        self.review(assertion, true_result)
        initial = self.journal.assess_claim(assertion.key)
        tutorial = ArtifactRevision(ArtifactKind.TUTORIAL, key("connector-guide"))
        self.journal.track(tutorial, (initial.id,), reviewer=EDITOR)
        self.review(assertion, counter_result, finding=Finding.CONTRADICTS, review_id="review-2")
        conflict = self.journal.assess_claim(assertion.key).assessment
        self.assertEqual((conflict.status, conflict.support, conflict.contradictions),
                         ("conflict", (true_result,), (counter_result,)))
        self.assertEqual(self.journal.invalidations()[0].reasons, ("contradictory_evidence",))

        self.journal.withdraw_source(test.key, reviewer=EDITOR, reason="Synthetic retraction")
        self.assertIsNone(self.journal.citation(counter_result))
        self.assertEqual(self.journal.assess_claim(assertion.key).assessment.reason, "source_withdrawn")
        self.assertEqual(self.journal.invalidations()[0].artifact, tutorial)
        self.assertEqual(self.journal.invalidations()[0].reasons, ("source_withdrawn",))
        self.journal.close()
        self.journal = self.open_journal()
        self.assertEqual(self.journal.invalidations()[0].reasons, ("source_withdrawn",))
        with self.assertRaisesRegex(ValueError, "source_withdrawn"):
            self.journal.add_source(test, reviewer=EDITOR)

    def test_reviewer_identity_authority_ranking_and_stale_review(self):
        vendor = source("vendor", SourceKind.MANUFACTURER)
        standard = source("standard", SourceKind.STANDARD)
        vendor_id = self.enroll(vendor, evidence(vendor))
        standard_id = self.enroll(standard, evidence(standard))
        assertion = claim()
        self.journal.add_claim(assertion, reviewer=EDITOR)
        approval = Review("test-review", assertion.key, vendor_id, Finding.SUPPORTS,
                          Confidence.MEDIUM, "Synthetic checked passage")
        for forged in ("imported-agent", RIGHTS):
            with self.subTest(forged=forged), self.assertRaises(PermissionError):
                self.journal.add_review(approval, reviewer=forged)

        self.journal.add_review(approval, reviewer=EDITOR)
        self.review(assertion, standard_id, review_id="review-2")
        accepted = self.journal.assess_claim(assertion.key)
        self.assertEqual(accepted.assessment.support, (standard_id, vendor_id))
        draft = ArtifactRevision(ArtifactKind.DRAFT, key("working-copy"))
        self.journal.track(draft, (accepted.id,), reviewer=EDITOR)
        review_entry = next(item for item in self.journal.history() if item.key == approval.id)
        self.assertEqual((review_entry.actor, review_entry.data["confidence"]), (EDITOR, "medium"))
        self.journal.withdraw_review("review-2", reviewer=EDITOR, reason="Synthetic correction")
        self.assertEqual(self.journal.invalidations()[0].reasons, ("evidence_basis_changed",))
        self.journal.close()
        self.journal = self.open_journal(reviewers={RIGHTS: REVIEWERS[RIGHTS]})
        self.assertEqual(self.journal.assess_claim(assertion.key).assessment.reason, "reviewer_unavailable")

    def test_rollback_records_new_revision_and_needs_fresh_review(self):
        src = source()
        evidence_id = self.enroll(src, evidence(src))
        original = claim()
        updated = replace(original, key=key("spec", "r2"), text="A corrected specification.", supersedes="r1")
        restored = replace(original, key=key("spec", "r3"), supersedes="r2")
        self.journal.add_claim(original, reviewer=EDITOR)
        self.review(original, evidence_id)
        receipt = self.journal.assess_claim(original.key)
        draft = ArtifactRevision(ArtifactKind.DRAFT, key("first-draft"))
        self.journal.track(draft, (receipt.id,), reviewer=EDITOR)
        with self.assertRaisesRegex(ValueError, "correction_reason_required"):
            self.journal.add_claim(updated, reviewer=EDITOR)
        self.journal.add_claim(updated, reviewer=EDITOR, reason="Synthetic correction")
        with self.assertRaisesRegex(ValueError, "invalid_correction_rollback"):
            self.journal.add_claim(replace(restored, text="Different words"), reviewer=EDITOR,
                                   reason="Synthetic rollback", rollback_to="r1")
        self.journal.add_claim(restored, reviewer=EDITOR, reason="Synthetic rollback", rollback_to="r1")
        self.journal.add_claim(original, reviewer=EDITOR)  # Replay cannot make it current.
        self.assertEqual(self.journal.assess_claim(restored.key).assessment.status, "abstain")
        self.assertEqual(self.journal.invalidations()[0].reasons, ("claim_superseded",))
        self.review(restored, evidence_id, review_id="review-3")
        self.assertEqual(self.journal.assess_claim(restored.key).assessment.status, "supported")
        history = [event for event in self.journal.history() if event.kind == "claim"]
        self.assertEqual([event.data["record"]["key"]["revision"] for event in history], ["r1", "r2", "r3"])
        self.assertEqual(history[-1].data["rollback_to"], "r1")
        self.assertEqual(self.journal.invalidations()[0].decision_id, receipt.id)

    def test_source_revision_and_unverified_statement_do_not_reuse_evidence(self):
        src = source()
        evidence_id = self.enroll(src, evidence(src))
        unsupported = replace(claim(), kind=ClaimKind.UNVERIFIED_ASSERTION)
        self.journal.add_claim(unsupported, reviewer=EDITOR)
        self.review(unsupported, evidence_id)
        self.assertEqual(self.journal.assess_claim(unsupported.key).assessment.status, "abstain")

        other = claim("other")
        self.journal.add_claim(other, reviewer=EDITOR)
        self.review(other, evidence_id, review_id="other-review")
        self.journal.add_source(replace(src, key=key("guide", "r2"), supersedes="r1"),
                                reviewer=EDITOR, reason="Updated capture")
        self.assertEqual(self.journal.assess_claim(other.key).assessment.reason, "source_superseded")
        self.assertIsNone(self.journal.citation(evidence_id))

    def test_source_authority_depends_on_claim_scope(self):
        artist = source("artist-statement", SourceKind.ARTIST)
        evidence_id = self.enroll(artist, evidence(artist))
        technical = claim()
        credit = replace(technical, key=key("credit"), scope=ClaimScope.CREDIT)
        for assertion in (technical, credit):
            self.journal.add_claim(assertion, reviewer=EDITOR)
            self.review(assertion, evidence_id, review_id=assertion.key.identifier)
        self.assertEqual(self.journal.assess_claim(technical.key).assessment.reason, "source_authority_insufficient")
        self.assertEqual(self.journal.assess_claim(credit.key).assessment.status, "supported")

    def test_concurrent_corrections_share_one_current_predecessor(self):
        original = claim()
        self.journal.add_claim(original, reviewer=EDITOR)

        def correct(revision):
            with self.open_journal() as connection:
                try:
                    connection.add_claim(
                        replace(original, key=key("spec", revision), supersedes="r1"),
                        reviewer=EDITOR, reason="Synthetic concurrent correction",
                    )
                    return "committed"
                except ValueError as exc:
                    return str(exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(correct, ("r2-a", "r2-b")), ["committed", "current_predecessor_required"])
        self.assertEqual(len([event for event in self.journal.history() if event.kind == "claim"]), 2)

    def test_private_storage_and_append_only_records(self):
        self.journal.add_claim(claim(), reviewer=EDITOR)
        path = self.root / "decisions.sqlite3"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with sqlite3.connect(path) as raw:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable_event"):
                raw.execute("UPDATE events SET data='{}'")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable_event"):
                raw.execute("DELETE FROM events")

        repo = Path(self.temp.name) / "checkout"
        (repo / ".git").mkdir(parents=True)
        (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        with self.assertRaisesRegex(ValueError, "outside_git"):
            DecisionJournal(repo / "private", reviewers=REVIEWERS)
        public = Path(self.temp.name) / "public"
        public.mkdir()
        public.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "owner_only"):
            DecisionJournal(public, reviewers=REVIEWERS)
