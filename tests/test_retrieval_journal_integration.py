"""Integration with the independently reviewed #4/#15 journal branch."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from vjsmag.retrieval_benchmark import synthetic_fixture
from vjsmag.retrieval_index import RetrievalIndex, Scope
from vjsmag.retrieval_journal import JournalBinding, JournalLineage

try:
    from vjsmag.decision_journal import DecisionJournal, ReviewerRole
    from vjsmag.lineage import (
        ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord,
        Finding, Locator, LocatorKind, Review, RevisionKey, SourceKind, SourceRevision,
    )
    from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsRequest, RightsScope, Use
except ModuleNotFoundError as exc:
    if exc.name != "vjsmag.decision_journal":
        raise
    JOURNAL_AVAILABLE = False
else:
    JOURNAL_AVAILABLE = True


@unittest.skipUnless(JOURNAL_AVAILABLE, "evidence and rights journal is reviewed separately in PR #59")
class JournalIntegration(unittest.TestCase):
    def test_exact_quote_withdrawal_invalidates_a_persistent_citation(self):
        context, claims, catalog, _ = synthetic_fixture()
        claim = claims[0]
        entry = catalog.entries[0]
        evidence = context.authority.indexable(context, claim)[0]
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)

        def key(identifier, revision="r1"):
            return RevisionKey("retrieval-fixture", identifier, revision)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            roles = {"fixture-editor": frozenset({ReviewerRole.EVIDENCE}),
                     "fixture-rights": frozenset({ReviewerRole.RIGHTS})}
            with DecisionJournal(root / "journal", reviewers=roles, clock=lambda: now) as journal:
                source_key = key("source", evidence.revision)
                media_key = key("media")
                claim_key = key("claim")
                journal.add_source(SourceRevision(
                    source_key, entry.source.canonical_uri, SourceKind.OFFICIAL_DOCUMENTATION,
                    entry.source.publisher, entry.source.snapshot_sha256, entry.source.locale,
                ), reviewer="fixture-editor")
                journal_evidence = journal.add_evidence(EvidenceRecord(
                    EvidenceKey(source_key, "fixture", "fixture", "fixture", 1, "EV-fixture"),
                    Locator(LocatorKind.HEADING, evidence.locator, 0, len(evidence.passage)),
                    evidence.passage,
                ), reviewer="fixture-editor")
                journal.add_claim(ClaimRevision(claim_key, claim.text, ClaimKind.FACT, ClaimScope.TECHNICAL),
                                  reviewer="fixture-editor")
                journal.add_review(Review(
                    "review-fixture", claim_key, journal_evidence, Finding.SUPPORTS,
                    Confidence.HIGH, "Synthetic review",
                ), reviewer="fixture-editor")
                journal.add_media(MediaRevision(
                    media_key, source_key, MediaKind.WORK, ("fixture-creator",), ("fixture-holder",),
                ), reviewer="fixture-rights")
                requests = tuple(RightsRequest(media_key, RightsScope(
                    use, "CA", "local", context.purpose,
                )) for use in (Use.INDEX, Use.VIEW, Use.QUOTE))
                for request in requests:
                    journal.add_grant(RightsGrant(
                        f"grant-{request.scope.use}", media_key, "fixture-holder", request.scope,
                        Consent.ALLOW, now, now + timedelta(days=1), "Synthetic terms", "fixture-proof",
                    ), reviewer="fixture-rights")
                bridge = JournalLineage(journal, {
                    entry.id: JournalBinding(claim_key, journal_evidence, *requests),
                })
                private_catalog = replace(catalog, entries=(entry,), nodes=(), relations=(), lineage=bridge)
                engine = RetrievalIndex(root / "index", Scope.from_context(context, "public"))
                self.assertEqual(engine.rebuild(context, (claim,), private_catalog).indexed, 1)
                result = engine.query("sonarix", (claim,), context, private_catalog)
                self.assertEqual(result.citations[0].evidence_id, evidence.id)
                journal.withdraw_grant("grant-quote", reviewer="fixture-rights", reason="Synthetic withdrawal")
                self.assertEqual(engine.query("sonarix", (claim,), context, private_catalog).reason, "stale_index")
                self.assertFalse(list((root / "index").glob("*.sqlite3")))
