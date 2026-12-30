import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from vjsmag.authority import SourceAuthority
from vjsmag.evidence import Evidence, Hit
from vjsmag.editorial import exact_quote
from vjsmag.gateway import answer, export_evidence
from vjsmag.local_runtime import generate
from vjsmag.retrieval import search

from test_core import NOW, PURPOSE, attach, attachment, fixture, fixture_grants
from test_runtime import APPROVAL, REQUEST, ROUTE


class TrustBoundaries(unittest.TestCase):
    def test_missing_authority_or_wrong_scope_denies_before_parsing(self):
        evidence, claim, context = fixture()
        authority = context.authority
        with patch("vjsmag.authority.strict_json", side_effect=AssertionError("unauthorized parse")):
            for caller, ref, revision in (
                (context, "unregistered-source", evidence.revision),
                (context, evidence.source_ref, "other-revision"),
                (replace(context, purpose="ungranted"), evidence.source_ref, evidence.revision),
                (replace(context, principal="synthetic-reader"), evidence.source_ref, evidence.revision),
                (authority.context("unknown", PURPOSE), evidence.source_ref, evidence.revision),
            ):
                with self.subTest(ref=ref, revision=revision, role=caller.role):
                    self.assertIsNone(authority.intake(caller, ref, revision, b"{}"))
                    if caller is not context:
                        self.assertEqual(search("Sonar", (claim,), caller), ())

    def test_intake_pins_exact_passage_and_rejects_malformed_or_authority_fields(self):
        evidence, _, context = fixture()
        for raw in (
            b"\xff", b"<synthetic-attachment>", b'{"locator":"a","locator":"b"}',
            b" " * 8193, attachment(replace(evidence, passage="Unpinned alternate caption")),
            attachment(evidence, rights="granted", review="approved", reviewer="synthetic-editor"),
            attachment(evidence, api_key="synthetic secret-like field"),
        ):
            with self.subTest(size=len(raw)):
                self.assertIsNone(context.authority.intake(context, evidence.source_ref, evidence.revision, raw))

    def test_forged_review_hit_and_claim_rewrite_cannot_reuse_authority(self):
        evidence, claim, context = fixture(review=False)
        authority = context.authority
        forged = Hit(claim, evidence)
        self.assertEqual(answer((forged,), context).status, "denied")
        self.assertEqual(exact_quote(evidence.passage, forged, context), "insufficient_evidence")
        reader = authority.context("synthetic-reader", PURPOSE)
        self.assertFalse(authority.record_review(replace(reader, role="editor"), claim, evidence.id, "supported"))
        self.assertFalse(authority.record_review(replace(context), claim, evidence.id, "supported"))
        self.assertFalse(authority.record_review(context, claim, evidence.id, "approved"))
        self.assertEqual(search("Sonar", (claim,), context), ())

        self.assertTrue(authority.record_review(context, claim, evidence.id, "supported"))
        hits = search("Sonar", (claim,), context)
        self.assertEqual(answer(hits, context).cited_ids, (evidence.id,))
        self.assertEqual(answer(hits, replace(context)).status, "denied")
        self.assertEqual(answer((forged,), context).status, "denied")
        changed = replace(claim, text="Synthetic slate invented claim")
        self.assertEqual(search("slate", (changed,), context), ())
        authority.register_claim(changed)
        self.assertEqual(answer(hits, context).status, "denied")
        self.assertEqual(search("slate", (changed,), context), ())
        self.assertTrue(authority.record_review(context, changed, evidence.id, "supported"))
        self.assertEqual(answer(search("slate", (changed,), context), context).cited_ids, (evidence.id,))
        self.assertEqual(search("invented", (changed,), context), ())
        self.assertEqual(answer(hits, context).status, "denied")

    def test_expired_or_conflicting_grants_do_not_reach_any_stage(self):
        clock = [NOW]
        evidence, claim, context = fixture(access="public", clock=lambda: clock[0])
        hits = search("Sonar", (claim,), context)
        clock[0] += timedelta(days=1)
        authority = context.authority
        self.assertIsNone(authority.intake(context, evidence.source_ref, evidence.revision, attachment(evidence)))
        self.assertFalse(authority.record_review(context, claim, evidence.id, "supported"))
        self.assertEqual(search("Sonar", (claim,), context), ())
        self.assertEqual(answer(hits, context).status, "denied")
        self.assertEqual(export_evidence(hits, context).status, "denied")

        clock[0] = NOW
        self.assertEqual(answer(hits, context).status, "denied")

        evidence, claim, context = fixture(access="public")
        hits = search("Sonar", (claim,), context)
        authority = context.authority
        grants = fixture_grants(evidence)
        veto = replace(next(grant for grant in grants if grant.action == "retrieve"), consent=False)
        authority.replace_grants(grants + (veto,))
        self.assertEqual(search("Sonar", (claim,), context), ())
        self.assertEqual(answer(hits, context).status, "denied")

    def test_revision_and_access_are_operator_owned(self):
        evidence, claim, context = fixture(access="public")
        hits = search("Sonar", (claim,), context)
        authority = context.authority
        with self.assertRaises(ValueError):
            authority.set_source(SourceAuthority(
                evidence.source_ref, evidence.revision, "internal", frozenset({evidence.id}),
            ))
        current = replace(evidence, revision="r2")
        authority.set_source(SourceAuthority(
            current.source_ref, current.revision, current.access, frozenset({current.id}),
        ))
        self.assertIsNone(authority.intake(context, current.source_ref, current.revision, attachment(current)))
        self.assertEqual(search("Sonar", (claim,), context), ())
        self.assertEqual(answer(hits, context).status, "denied")

    def test_mixed_scope_batch_is_denied_and_public_export_needs_its_own_grant(self):
        public, claim, context = fixture(access="public", route=ROUTE, prompt_approvals=(APPROVAL,))
        private = Evidence("synthetic-2", "r1", "heading", "Sónar private reference", "restricted", "1")
        other_claim = replace(claim, id="c2")
        context.authority.replace_grants(fixture_grants(public) + fixture_grants(private))
        attach(context, private, other_claim)
        public_hits = search("Sonar", (claim,), context)
        mixed = search("Sonar", (claim, other_claim), context)
        self.assertEqual(len(mixed), 2)
        for result in (answer(mixed, context), export_evidence(mixed, context)):
            self.assertEqual((result.status, result.candidate, result.cited_ids), ("denied", "", ()))

        def fail(*_):
            self.fail("private data reached the transport")

        self.assertEqual(generate(mixed, context, REQUEST, transport=fail).status, "denied")
        self.assertEqual(export_evidence(public_hits, context).status, "public_export_candidate")
        context.authority.replace_grants(tuple(
            grant for grant in fixture_grants(public) + fixture_grants(private) if grant.action != "export"
        ))
        self.assertEqual(answer(public_hits, context).status, "extractive_candidate")
        self.assertEqual(export_evidence(public_hits, context).status, "denied")
        self.assertTrue(context.authority.record_review(context, claim, private.id, "supported"))
        self.assertEqual(search("Sonar", (claim,), context, limit=1), ())
        self.assertEqual(answer(public_hits, context).status, "denied")

    def test_revocation_during_ranking_discards_entire_snapshot(self):
        evidence, claim, context = fixture()
        authority = context.authority

        def revoke(_db, _words, considered, _limit):
            self.assertEqual(len(considered), 1)
            authority.revoke_source(evidence.source_ref)
            return considered

        with patch("vjsmag.retrieval._rank", side_effect=revoke):
            self.assertEqual(search("Sonar", (claim,), context), ())
        self.assertEqual(search("Sonar", (claim,), context), ())
