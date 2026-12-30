from dataclasses import replace
from datetime import timedelta

from vjsmag.decision_journal import ArtifactKind, ArtifactRevision, ReviewerRole
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsRequest, RightsScope, Use

from test_decision_journal import EDITOR, NOW, REVIEWERS, RIGHTS, JournalCase, key, source


def media(src, identifier, kind, **settings):
    return MediaRevision(key(identifier), src.key, kind, ("synthetic-maker",), ("synthetic-owner",), **settings)


def scope(use=Use.REPRODUCE):
    return RightsScope(use, "CA", "editorial-preview", "synthetic-example")


def grant(component, scope, **settings):
    values = {
        "id": f"{component.key.identifier}-{component.key.revision}-{scope.use}", "component": component.key,
        "holder": component.holders[0], "scope": scope, "consent": Consent.ALLOW,
        "starts_at": NOW - timedelta(days=1), "expires_at": NOW + timedelta(hours=1),
        "license": "Synthetic license", "proof_ref": "opaque-synthetic-proof",
    }
    return RightsGrant(**(values | settings))


class RightsTests(JournalCase):
    def setUp(self):
        super().setUp()
        self.src = source()
        self.journal.add_source(self.src, reviewer=EDITOR)

    def register(self, component):
        self.journal.add_media(component, reviewer=RIGHTS)
        return component

    def permit(self, component, terms, **settings):
        decision = grant(component, terms, **settings)
        self.journal.add_grant(decision, reviewer=RIGHTS)
        return decision

    def evaluate(self, component, terms, **settings):
        return self.journal.assess_rights(RightsRequest(component.key, terms, **settings))

    def test_all_uses_are_separate_and_training_is_disabled(self):
        artwork = self.register(media(
            self.src, "thumbnail", MediaKind.ARTWORK, publicly_accessible=True,
            alternative_description="Synthetic abstract thumbnail",
        ))
        for use in (Use.VIEW, Use.INDEX, Use.QUOTE, Use.TRANSLATE, Use.TRANSCRIBE, Use.REPRODUCE):
            with self.subTest(use=use):
                terms = scope(use)
                self.assertFalse(self.evaluate(artwork, terms).assessment.permitted)
                self.permit(artwork, terms)
                self.assertTrue(self.evaluate(artwork, terms).assessment.permitted)
                self.assertFalse(self.evaluate(artwork, replace(terms, territory="US")).assessment.permitted)
                self.assertFalse(self.evaluate(artwork, replace(terms, platform="other-local-preview")).assessment.permitted)
                self.assertFalse(self.evaluate(artwork, replace(terms, article_ref="synthetic-story")).assessment.permitted)
        with self.assertRaisesRegex(ValueError, "training_disabled"):
            self.permit(artwork, scope(Use.TRAIN))
        self.assertEqual(self.evaluate(artwork, scope(Use.TRAIN)).assessment.findings[0].reason,
                         "training_disabled")

    def test_public_thumbnail_and_link_do_not_clear_a_recording_or_soundtrack(self):
        art = self.register(media(self.src, "still", MediaKind.ARTWORK, publicly_accessible=True,
                                  alternative_description="Synthetic still"))
        music = self.register(media(self.src, "music", MediaKind.MUSIC))
        audio = self.register(media(self.src, "audio", MediaKind.SOUNDTRACK, components=(music.key,)))
        footage = self.register(media(self.src, "clip", MediaKind.FOOTAGE, components=(audio.key,),
                                      alternative_description="Synthetic video with audio"))
        captions = self.register(media(self.src, "captions", MediaKind.CAPTIONS))
        derivative = self.register(media(
            self.src, "cut", MediaKind.DERIVATIVE, components=(footage.key, captions.key),
            alternative_description="Synthetic edit",
        ))
        terms = scope()
        self.permit(art, terms)
        self.permit(derivative, terms)
        self.assertTrue(self.evaluate(art, terms).assessment.permitted)
        self.assertFalse(self.evaluate(footage, terms).assessment.permitted)
        self.permit(footage, terms)
        self.permit(captions, terms)
        self.assertEqual(
            {item.component_id for item in self.evaluate(derivative, terms).assessment.findings},
            {music.key.id, audio.key.id},
        )
        self.permit(audio, terms)
        self.assertFalse(self.evaluate(derivative, terms).assessment.permitted)
        self.permit(music, terms)
        self.assertTrue(self.evaluate(derivative, terms).assessment.permitted)

    def test_attribution_accessibility_embargo_and_synthetic_disclosure(self):
        terms = scope()
        artwork = self.register(media(
            self.src, "illustration", MediaKind.ARTWORK, synthetic=True,
            embargo_until=NOW + timedelta(minutes=10), publicly_accessible=True,
        ))
        self.permit(artwork, terms, attribution="Credit synthetic maker")
        findings = {item.reason for item in self.evaluate(artwork, terms).assessment.findings}
        self.assertEqual(findings, {"alternative_description_missing", "synthetic_disclosure_missing",
                                    "attribution_missing", "embargoed"})
        self.now += timedelta(minutes=10)
        complete = replace(artwork, key=key("illustration", "r2"), supersedes="r1",
                           alternative_description="Synthetic light pattern")
        self.journal.add_media(complete, reviewer=RIGHTS, reason="Added access metadata")
        self.assertEqual(self.evaluate(complete, terms).assessment.findings[0].reason, "permission_missing")
        self.permit(complete, terms, attribution="Credit synthetic maker")
        self.assertTrue(self.evaluate(
            complete, terms, attributions=("Credit synthetic maker",), disclose_synthetic_origin=True,
        ).assessment.permitted)

    def test_owner_change_requires_fresh_permission_from_every_current_holder(self):
        original = self.register(media(self.src, "captions", MediaKind.CAPTIONS))
        terms = scope(Use.TRANSLATE)
        self.permit(original, terms)
        receipt = self.evaluate(original, terms)
        artifact = ArtifactRevision(ArtifactKind.TRANSCRIPT, key("translated-captions"))
        self.journal.track(artifact, (receipt.id,), reviewer=EDITOR)

        with self.assertRaisesRegex(ValueError, "immutable_key"):
            self.journal.add_media(replace(original, holders=("new-owner",)), reviewer=RIGHTS)
        current = replace(original, key=key("captions", "r2"), holders=("new-owner", "co-owner"), supersedes="r1")
        self.journal.add_media(current, reviewer=RIGHTS, reason="Synthetic owner transfer")
        self.assertFalse(self.evaluate(current, terms).assessment.permitted)
        self.assertEqual(self.journal.invalidations()[0].reasons, ("component_superseded",))
        with self.assertRaisesRegex(ValueError, "current_holder_required"):
            self.permit(current, terms, id="old-holder", holder="synthetic-owner")
        self.permit(current, terms)
        self.assertFalse(self.evaluate(current, terms).assessment.permitted)
        self.permit(current, terms, id="co-holder", holder="co-owner")
        self.assertTrue(self.evaluate(current, terms).assessment.permitted)

    def test_expiry_and_withdrawal_invalidate_prior_suggestions_and_indexes(self):
        captions = self.register(media(self.src, "caption-file", MediaKind.CAPTIONS))
        quote = scope(Use.QUOTE)
        index = scope(Use.INDEX)
        permission = self.permit(captions, quote)
        self.permit(captions, index, expires_at=NOW + timedelta(minutes=5))
        quote_decision = self.evaluate(captions, quote)
        index_decision = self.evaluate(captions, index)
        proposal = ArtifactRevision(ArtifactKind.SUGGESTION, key("quote-proposal"))
        index_artifact = ArtifactRevision(ArtifactKind.INDEX, key("captions-index"))
        self.journal.track(proposal, (quote_decision.id,), reviewer=EDITOR)
        self.journal.track(index_artifact, (index_decision.id,), reviewer=EDITOR)
        self.assertEqual(self.journal.invalidations(), ())

        self.journal.withdraw_grant(permission.id, reviewer=RIGHTS, reason="Synthetic revoked quote")
        self.now += timedelta(minutes=5)
        findings = {item.artifact: item.reasons for item in self.journal.invalidations()}
        self.assertEqual(findings, {proposal: ("permission_withdrawn",), index_artifact: ("permission_expired",)})
        self.journal.close()
        self.now = NOW
        self.journal = self.open_journal()
        self.assertEqual({item.artifact: item.reasons for item in self.journal.invalidations()}, findings)
        self.permit(captions, quote, id="new-quote-grant")
        self.assertTrue(self.evaluate(captions, quote).assessment.permitted)
        self.assertIn(("rights_basis_changed",), [item.reasons for item in self.journal.invalidations()])

    def test_artifacts_require_a_receipt_for_the_specific_media_use(self):
        captions = self.register(media(self.src, "caption-file", MediaKind.CAPTIONS))
        self.permit(captions, scope(Use.VIEW))
        view = self.evaluate(captions, scope(Use.VIEW))
        for kind, use in (
            (ArtifactKind.QUOTE, Use.QUOTE), (ArtifactKind.TRANSCRIPT, Use.TRANSCRIBE),
            (ArtifactKind.INDEX, Use.INDEX),
        ):
            with self.subTest(kind=kind):
                artifact = ArtifactRevision(kind, key("derived-captions"))
                with self.assertRaisesRegex(ValueError, "artifact_rights_required"):
                    self.journal.track(artifact, (view.id,), reviewer=EDITOR)
                self.permit(captions, scope(use))
                decision = self.evaluate(captions, scope(use))
                self.journal.track(artifact, (decision.id,), reviewer=EDITOR)
        self.assertEqual(self.journal.invalidations(), ())

    def test_conflicting_denial_survives_reviewer_removal_and_source_retraction(self):
        clip = self.register(media(self.src, "capture", MediaKind.RECORDING))
        terms = scope(Use.VIEW)
        with self.assertRaises(PermissionError):
            self.journal.add_grant(grant(clip, terms), reviewer=EDITOR)
        self.permit(clip, terms)
        other = "synthetic-second-rights-reviewer"
        self.journal.close()
        self.journal = self.open_journal(reviewers=REVIEWERS | {other: frozenset({ReviewerRole.RIGHTS})})
        self.journal.add_grant(grant(clip, terms, id="denial", consent=Consent.DENY), reviewer=other)
        self.assertEqual(self.evaluate(clip, terms).assessment.findings[0].reason, "permission_denied")
        self.journal.close()
        self.journal = self.open_journal()
        self.assertEqual(self.evaluate(clip, terms).assessment.findings[0].reason, "permission_denied")
        self.journal.withdraw_grant("denial", reviewer=RIGHTS, reason="Synthetic terms corrected")
        decision = self.evaluate(clip, terms)
        artifact = ArtifactRevision(ArtifactKind.SUGGESTION, key("recording-suggestion"))
        self.journal.track(artifact, (decision.id,), reviewer=EDITOR)
        self.journal.withdraw_source(self.src.key, reviewer=EDITOR, reason="Synthetic source withdrawal")
        self.assertEqual(self.journal.invalidations()[0].reasons, ("source_withdrawn",))

    def test_external_link_ownership_and_unmodeled_restrictions_need_review(self):
        external = replace(source("external"), reference="https://tv.example.invalid/synthetic-recording")
        self.journal.add_source(external, reviewer=EDITOR)
        recorded = self.register(media(external, "linked-recording", MediaKind.RECORDING, publicly_accessible=True))
        unknown = self.register(replace(recorded, key=key("unknown-recording"), holders=()))
        terms = scope(Use.VIEW)
        self.assertEqual(self.evaluate(recorded, terms).assessment.findings[0].reason, "permission_missing")
        self.assertEqual(self.evaluate(unknown, terms).assessment.findings[0].reason, "holder_unknown")
        self.permit(recorded, terms, restrictions=("Synthetic condition requires independent legal review",))
        self.assertEqual(self.evaluate(recorded, terms).assessment.findings[0].reason, "restrictions_require_review")
