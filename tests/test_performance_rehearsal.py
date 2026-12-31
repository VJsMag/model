"""Public synthetic tests for VJ performance evidence and offline rehearsal decisions."""

from dataclasses import replace
from datetime import date, datetime, timezone
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding as ReviewFinding, Locator, LocatorKind, RevisionKey, Review,
    SourceKind, SourceRevision,
)
from vjsmag.performance import Authority, CatalogueEvidence, Control, Effect, EffectKind, Feature, Support
from vjsmag.performance_fixtures import (
    MIDI, NOTCH, PROFILES, RESOLUME, SCENARIOS, VDMX, FixtureEvidence, evaluate, run,
)
from vjsmag.performance_rehearsal import Clock, Decision, SourceState, Tempo, Trigger, TryFallback, simulate
from vjsmag.signal_types import Protocol
from vjsmag.software import Basis, Catalog, Edition, Facet, Fact, Label, Product, Question, Release


class RehearsalTests(unittest.TestCase):
    def test_synthetic_scenarios_match_expected_trace_and_unchanged_live_status(self):
        report = evaluate()
        self.assertGreaterEqual(report["scenario_count"], 20)
        self.assertEqual(report["scenario_count"], 36)
        self.assertEqual(report["operator_tests_executed"], 0)
        self.assertEqual(report["unexpected_virtual_actions"], 0)
        self.assertTrue(report["simulated_only"])
        for row in report["rows"]:
            with self.subTest(case=row["id"]):
                self.assertTrue(row["matched"])
                for step in row["trace"]["decisions"]:
                    self.assertTrue(step["step"] and step["rollback"] and step["uncertainty"])
                    for finding in step["findings"]:
                        self.assertEqual(finding["profile"], row["trace"]["release"])
                        for reference in finding["references"]:
                            self.assertIs(reference["authority"], Authority.SYNTHETIC)
                            self.assertTrue(reference["locator"])

    def test_profiles_pin_the_workflow_and_differ_for_prepare_and_clock(self):
        self.assertEqual({item.system for item in PROFILES}, {"Resolume", "VDMX", "TouchDesigner", "Notch", "Custom creative code"})
        self.assertEqual(len({item.profile.workflow for item in PROFILES}), 5)
        self.assertEqual(len({item.profile.release for item in PROFILES}), 5)
        for item in PROFILES:
            self.assertTrue(item.model_notes)
            self.assertIn("synthetic", item.profile.release.version)
        clock = FixtureEvidence(VDMX.profile).lookup(VDMX.profile, Feature.BEAT_GRID)
        self.assertIs(clock.support, Support.UNKNOWN)
        self.assertIs(FixtureEvidence(NOTCH.profile).lookup(NOTCH.profile, Feature.OSC).support, Support.UNSUPPORTED)
        immediate = simulate(VDMX, VDMX.profile, (Trigger(Fraction(3, 5), cue="house-cue"),), FixtureEvidence(VDMX.profile))
        held = simulate(RESOLUME, RESOLUME.profile, (Trigger(Fraction(3, 5), cue="house-cue"),), FixtureEvidence(RESOLUME.profile))
        self.assertIs(immediate.decisions[0].decision, Decision.SIMULATED)
        self.assertIs(held.decisions[0].decision, Decision.RESCHEDULE)

    def test_tempo_change_is_phase_continuous_and_reschedule_does_not_apply_cue(self):
        result = simulate(
            RESOLUME, RESOLUME.profile, (
                Tempo(Fraction(1), Fraction(90)), Trigger(Fraction(2), cue="house-cue"),
            ), FixtureEvidence(RESOLUME.profile),
        )
        self.assertEqual(result.decisions[0].beat, 2)
        self.assertEqual(result.decisions[1].beat, Fraction(7, 2))
        self.assertEqual(result.decisions[1].next_at, Fraction(7, 3))
        self.assertEqual(result.active, (("hero", "house"),))
        self.assertEqual(result.show_revision, "r1")
        self.assertEqual(result.planned, result.release)
        locked = simulate(
            RESOLUME, RESOLUME.profile, (Clock(Fraction(1), True), Trigger(Fraction(2), cue="house-cue")),
            FixtureEvidence(RESOLUME.profile),
        )
        self.assertIsNone(locked.decisions[-1].beat)
        self.assertIsNone(locked.decisions[-1].next_at)
        self.assertIs(locked.decisions[-1].decision, Decision.HELD)

    def test_simultaneous_source_loss_precedes_cue_and_conflicting_observations_reject(self):
        result = simulate(
            RESOLUME, RESOLUME.profile, (
                Trigger(Fraction(2), cue="guest-cue"),
                SourceState(Fraction(2), "guest-feed", False),
            ), FixtureEvidence(RESOLUME.profile),
        )
        self.assertEqual([item.reason for item in result.decisions], ["inactive_source_missing", "source_missing"])
        self.assertEqual(result.active, (("hero", "house"),))
        with self.assertRaisesRegex(ValueError, "ambiguous_simultaneous_observations"):
            simulate(RESOLUME, RESOLUME.profile, (SourceState(Fraction(2), "guest-feed", False),
                     SourceState(Fraction(2), "guest-feed", True)), FixtureEvidence(RESOLUME.profile))
        with self.assertRaisesRegex(ValueError, "bounded_monotonic"):
            simulate(RESOLUME, RESOLUME.profile, (SourceState(Fraction(2), "guest-feed", False),
                     Trigger(Fraction(1), cue="guest-cue")), FixtureEvidence(RESOLUME.profile))

    def test_fallback_requires_an_explicit_event_and_a_safe_approved_layer(self):
        cases = {case.id: case for case in SCENARIOS}
        suggested = run(cases["interruption-preview-only"])
        activated = run(cases["emergency-fallback"])
        self.assertEqual(suggested.decisions[-1].decision, Decision.PREVIEW_FALLBACK)
        self.assertEqual(suggested.active, ())
        self.assertEqual(activated.decisions[-1].decision, Decision.FALLBACK)
        self.assertEqual(activated.active, (("hero", "safety"),))
        repeated = simulate(RESOLUME, RESOLUME.profile, (TryFallback(Fraction(1), "hero"), TryFallback(Fraction(1), "hero")),
                            FixtureEvidence(RESOLUME.profile))
        self.assertEqual(tuple(item.decision for item in repeated.decisions), (Decision.FALLBACK, Decision.OBSERVED))
        unbounded = replace(RESOLUME, layers=(
            replace(RESOLUME.layers[0], effects=(Effect("dangerously-open-loop", EffectKind.FEEDBACK),)),
            *RESOLUME.layers[1:],
        ))
        held = simulate(unbounded, unbounded.profile, (TryFallback(Fraction(1), "hero"),), FixtureEvidence(unbounded.profile))
        self.assertEqual(held.decisions[0].reason, "feedback_unbounded")
        self.assertEqual(held.active, (("hero", "house"),))
        unready = replace(RESOLUME, sources=tuple(replace(item, fallback_ready=False) if item.id == "reserve" else item
                                                 for item in RESOLUME.sources))
        held = simulate(unready, unready.profile, (TryFallback(Fraction(1), "hero"),), FixtureEvidence(unready.profile))
        self.assertEqual(held.decisions[0].reason, "fallback_unavailable")
        self.assertEqual(held.active, (("hero", "house"),))

    def test_wrong_version_and_missing_references_never_approve_a_virtual_action(self):
        class Empty:
            def lookup(self, profile, feature):
                result = FixtureEvidence(profile).lookup(profile, feature)
                return replace(result, references=())

        class Wrong:
            def lookup(self, profile, feature):
                return FixtureEvidence(VDMX.profile).lookup(VDMX.profile, feature)

        for evidence in (Empty(), Wrong()):
            with self.subTest(evidence=type(evidence).__name__):
                trace = simulate(RESOLUME, RESOLUME.profile, (Trigger(Fraction(1), control=MIDI),), evidence)
                self.assertEqual(trace.decisions[0].reason, "evidence_missing")
                self.assertIs(trace.decisions[0].decision, Decision.HELD)
        wrong = replace(RESOLUME.profile,
                        environment=replace(RESOLUME.profile.environment, os_version="wrong"))
        trace = simulate(RESOLUME, wrong, (Trigger(Fraction(1), cue="house-cue"),), FixtureEvidence(RESOLUME.profile))
        self.assertEqual(trace.decisions[0].reason, "profile_mismatch")
        self.assertNotEqual(trace.planned, trace.release)
        self.assertEqual(trace.decisions[0].findings, ())
        bar = simulate(RESOLUME, RESOLUME.profile, (Trigger(Fraction(2), cue="guest-cue"),),
                       FixtureEvidence(RESOLUME.profile, unavailable=(Feature.BAR_CUE,)))
        self.assertEqual(bar.decisions[0].reason, "evidence_missing")
        self.assertIn(Feature.BEAT_GRID, {item.feature for item in bar.decisions[0].findings if item.support is Support.SUPPORTED})
        real = replace(RESOLUME.profile, release=replace(RESOLUME.profile.release, product="resolume", version="7.0.0"))
        with self.assertRaisesRegex(ValueError, "synthetic_performance_profile_required"):
            FixtureEvidence(real)

        class RelabeledFixture:
            def lookup(self, profile, feature):
                return replace(FixtureEvidence(RESOLUME.profile).lookup(RESOLUME.profile, feature), profile=profile)

        trace = simulate(replace(RESOLUME, profile=real), real, (Trigger(Fraction(1), control=MIDI),), RelabeledFixture())
        self.assertEqual(trace.decisions[0].reason, "evidence_missing")
        self.assertEqual(trace.decisions[0].findings, ())

    def test_untyped_rehearsal_values_and_bad_show_links_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid_controller_binding"):
            Control(Protocol.OSC, "http://example.invalid/fixture")
        with self.assertRaisesRegex(ValueError, "invalid_controller_binding"):
            Control(Protocol.MIDI, "note:17:7")
        with self.assertRaisesRegex(ValueError, "invalid_controller_binding"):
            Control(Protocol.MIDI, "cc:1:128")
        with self.assertRaisesRegex(ValueError, "invalid_rehearsal_quantity"):
            Tempo(Fraction(1), Fraction(0))
        with self.assertRaisesRegex(ValueError, "unbound_show_record"):
            replace(RESOLUME, cues=(replace(RESOLUME.cues[0], clip="safety"), *RESOLUME.cues[1:]))
        with self.assertRaisesRegex(ValueError, "overlapping_performance_sections"):
            replace(RESOLUME, sections=(RESOLUME.sections[0], replace(RESOLUME.sections[1], start=Fraction(3))))


class CatalogueBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.actor = "synthetic-reviewer"
        self.today = date(2026, 8, 1)
        self.now = datetime(2026, 8, 1, tzinfo=timezone.utc)
        self.journal = DecisionJournal(Path(self.work.name), reviewers={
            self.actor: frozenset({ReviewerRole.EVIDENCE}),
        }, clock=lambda: self.now)
        self.addCleanup(self.journal.close)
        self.profile = RESOLUME.profile
        release = self.profile.release
        self.product = Product(release.product, (Label("Synthetic software", "en"),),
                               (Edition(release.edition, (Label("Synthetic edition", "en"),)),),
                               "https://fixtures.example.invalid")

    def admit(self, feature, *, source_id, supported=True, kind=SourceKind.OFFICIAL_DOCUMENTATION, reports_only=False):
        release = self.profile.release
        topic = f"{self.profile.workflow.value.replace('_', '-')}-{feature.value}"
        question = Question(release, self.profile.environment, Facet.WORKFLOW, topic)
        basis = Basis.REPORTED if reports_only else Basis.TESTED if kind is SourceKind.REPRODUCED_TEST else Basis.OFFICIAL
        fact = Fact(source_id, question, basis, supported, "Synthetic exact workflow.", date(2026, 7, 1), date(2026, 9, 1))
        key = RevisionKey("vj-fixture", source_id, "spec-1")
        passage = "Synthetic documentation or operator evidence."
        self.journal.add_source(SourceRevision(
            key, f"https://evidence.example.invalid/{source_id}", kind, "fixture author",
            sha256(passage.encode()).hexdigest(), "en", product_version=release.version,
        ), reviewer=self.actor)
        evidence = EvidenceRecord(EvidenceKey(key, "fixture", self.actor, "synthetic", 1, source_id),
                                  Locator(LocatorKind.HEADING, "procedure", 0, len(passage)), passage)
        proof = self.journal.add_evidence(evidence, reviewer=self.actor)
        self.journal.add_claim(fact.claim(), reviewer=self.actor)
        self.journal.add_review(Review(
            source_id, fact.claim().key, proof, ReviewFinding.SUPPORTS, Confidence.HIGH, "Synthetic independent review.",
        ), reviewer=self.actor)
        return fact, key

    def catalogue(self, *facts, may_view=lambda _: True, on=None):
        return CatalogueEvidence(Catalog((self.product,), (Release(self.profile.release, date(2026, 7, 1)),), facts),
                                 self.journal, on or self.today, may_view)

    def test_catalogue_evidence_exact_feature_rights_expiry_and_withdrawal(self):
        fact, source = self.admit(Feature.CUE, source_id="cue-documentation")
        fixture = self.catalogue(fact)
        cited = fixture.lookup(self.profile, Feature.CUE)
        self.assertIs(cited.support, Support.SUPPORTED)
        self.assertEqual(cited.references[0].locator, "heading:procedure [0,45)")
        self.assertEqual(cited.references[0].authority, Authority.DOCUMENTED)
        self.assertIs(fixture.lookup(VDMX.profile, Feature.CUE).support, Support.UNKNOWN)
        self.assertIs(fixture.lookup(self.profile, Feature.OSC).support, Support.UNKNOWN)
        denied = self.catalogue(fact, may_view=lambda _: False).lookup(self.profile, Feature.CUE)
        self.assertIs(denied.support, Support.UNKNOWN)
        self.assertFalse(denied.references)
        self.assertIs(self.catalogue(fact, on=fact.review_by).lookup(self.profile, Feature.CUE).support, Support.UNKNOWN)
        self.journal.withdraw_source(source, reviewer=self.actor, reason="Synthetic withdrawal.")
        self.assertIs(fixture.lookup(self.profile, Feature.CUE).support, Support.UNKNOWN)

    def test_operator_and_documented_source_never_change_simulated_label(self):
        features = (Feature.CUE, Feature.DECK, Feature.DRAMATURGY, Feature.COMPOSITION, Feature.SHOW_FILE,
                    Feature.PACING, Feature.LAYERS, Feature.BEAT_GRID, Feature.BEAT_CUE)
        facts = tuple(self.admit(feature, source_id=f"proof-{feature}", kind=(
            SourceKind.REPRODUCED_TEST if feature is Feature.CUE else SourceKind.OFFICIAL_DOCUMENTATION
        ))[0] for feature in features)
        fixture = self.catalogue(*facts)
        result = simulate(RESOLUME, self.profile, (Trigger(Fraction(1), cue="house-cue"),), fixture)
        self.assertTrue(result.simulated_only)
        self.assertEqual(result.operator_tests_executed, 0)
        self.assertEqual(result.decisions[0].decision, Decision.SIMULATED)
        authorities = {cite.authority for finding in result.decisions[0].findings for cite in finding.references}
        self.assertEqual(authorities, {Authority.DOCUMENTED, Authority.OPERATOR})

    def test_conflict_requires_viewable_citations_and_reports_are_insufficient(self):
        positive, _ = self.admit(Feature.CUE, source_id="yes")
        negative, _ = self.admit(Feature.CUE, source_id="no", supported=False)
        found = self.catalogue(positive, negative).lookup(self.profile, Feature.CUE)
        self.assertIs(found.support, Support.CONFLICT)
        self.assertEqual(len(found.references), 2)
        excluded = self.catalogue(negative).lookup(self.profile, Feature.CUE)
        self.assertIs(excluded.support, Support.UNSUPPORTED)
        private = self.catalogue(positive, negative, may_view=lambda item: item.source.identifier == "yes")
        self.assertIs(private.lookup(self.profile, Feature.CUE).support, Support.UNKNOWN)
        reported, _ = self.admit(Feature.CUE, source_id="report", kind=SourceKind.COMMUNITY, reports_only=True)
        self.assertIs(self.catalogue(reported).lookup(self.profile, Feature.CUE).support, Support.UNKNOWN)
