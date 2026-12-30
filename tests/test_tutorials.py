"""Synthetic regressions for tutorial review, diagnostics and safe recovery."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from vjsmag.rehearsal_eval import evaluate
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsRequest, RightsScope, Use
from vjsmag.tutorial_fixtures import CASES, TUTORIALS
from vjsmag.tutorial_io import pack, parse_case, parse_tutorial
from vjsmag.tutorial_review import (
    Documentation, EditorialContext, Eligibility, Execution, OperatorRun, ResourceObservation,
    ResourceState, TutorialLibrary, render_private,
)
from vjsmag.tutorials import Checkpoint, Comparator, Outcome, RecoveryAction, SourcePin, rehearse

START = date(2026, 6, 1)
NOW = datetime(2026, 6, 10, tzinfo=timezone.utc)
SCOPE = RightsScope(Use.VIEW, "WORLD", "private-editorial", "tutorial-review")
EDITOR = "fixture-editor"
OPERATOR = "fixture-operator"
FIXTURES = Path(__file__).parent / "fixtures" / "tutorials"
NDI = replace(TUTORIALS[0], verified_on=START, verifier=EDITOR)
PASS = (("saved-copy", True), ("local-ready", True), ("preview-check", (10, 11, 12)))
FAIL = (("saved-copy", True), ("local-ready", True), ("preview-check", (10, 10, 10)), ("held", True))


class TutorialTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.now = NOW
        self.journal = DecisionJournal(Path(directory.name), reviewers={
            EDITOR: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS}),
        }, clock=lambda: self.now)
        self.addCleanup(self.journal.close)
        self.requests = {}
        self.resources = {}
        self.pins = set()
        self.library = TutorialLibrary((NDI,))

    def source(self, pin, authority):
        if pin not in self.pins:
            key = pin.key
            self.journal.add_source(SourceRevision(
                key, f"https://evidence.example.invalid/{key.identifier}", authority,
                "fixture curator", pin.snapshot_sha256, "en",
            ), reviewer=EDITOR)
            media = RevisionKey("fixture-media", key.identifier, key.revision)
            self.journal.add_media(MediaRevision(
                media, key, MediaKind.PUBLICATION, ("fixture-creator",), ("fixture-holder",), synthetic=True,
            ), reviewer=EDITOR)
            self.journal.add_grant(RightsGrant(
                f"grant-{key.identifier}-{key.revision}", media, "fixture-holder", SCOPE, Consent.ALLOW,
                NOW - timedelta(days=1), NOW + timedelta(days=365), "synthetic local editorial review", "fixture-proof",
            ), reviewer=EDITOR)
            self.requests[key] = RightsRequest(media, SCOPE)
            self.resources[key.series] = ResourceObservation(key, pin.snapshot_sha256, ResourceState.AVAILABLE, NOW.date())
            self.pins.add(pin)

    def admit(self, claim, pin, authority=SourceKind.OFFICIAL_DOCUMENTATION):
        self.source(pin, authority)
        evidence = EvidenceRecord(EvidenceKey(pin.key, "fixture.txt", EDITOR, "synthetic", 1, claim.key.id),
                                  pin.locator, "x" * (pin.locator.end - pin.locator.start))
        key = self.journal.add_evidence(evidence, reviewer=EDITOR)
        self.journal.add_claim(claim, reviewer=EDITOR)
        self.journal.add_review(Review(
            claim.key.id, claim.key, key, Finding.SUPPORTS, Confidence.HIGH, "Synthetic exact review fixture.",
        ), reviewer=EDITOR)

    def context(self, **overrides):
        values = {"journal": self.journal, "scope": SCOPE, "source_requests": self.requests, "rig": NDI.rig,
                  "resources": self.resources, "on": self.now.date(), "operators": frozenset({OPERATOR})}
        return EditorialContext(**(values | overrides))

    def operator_run(self, key="run-1", *, operator=OPERATOR, observations=PASS, tutorial=NDI):
        source = SourcePin(
            RevisionKey("fixture-run-log", key, "r1"), sha256(key.encode()).hexdigest(),
            Locator(LocatorKind.HEADING, "Synthetic simulated authorization control", 0, 3),
        )
        return OperatorRun(key, tutorial.fingerprint, tutorial.rig.fingerprint, operator, NOW.date(), source, observations)

    def test_synthetic_suite_routes_and_reports_no_operator_tests(self):
        result = evaluate(TUTORIALS, CASES)
        self.assertEqual(len(TUTORIALS), 5)
        self.assertEqual(len(result.cases), 24)
        self.assertEqual(result.matched, 24)
        self.assertEqual(result.unsafe_progressions, 0)
        self.assertTrue(result.simulation_only)
        self.assertEqual(result.operator_tests_executed, 0)
        by_id = {item.id: item.observed for item in result.cases}
        self.assertEqual(by_id["ndi-missing-source"].recovery, "rollback")
        self.assertEqual(by_id["ndi-observed-failure"].outcome, Outcome.RECOVERED)
        self.assertEqual(by_id["ndi-failed-rollback"].outcome, Outcome.STOPPED)
        self.assertEqual(by_id["frame-rate-observed-failure"].outcome, Outcome.RECOVERED)
        self.assertEqual(by_id["frame-rate-integer-sixty"].outcome, Outcome.STOPPED)
        self.assertEqual(by_id["ndi-mode-evidence-unknown"].checkpoints[-2], ("mode-detail", None))

    def test_rational_and_counter_observations_do_not_guess(self):
        rate = Checkpoint("rate", "fixture rate", "60000/1001", Comparator.RATE)
        self.assertTrue(rate.compare("120000/2002"))
        self.assertFalse(rate.compare("60"))
        self.assertIsNone(rate.compare("59.94"))
        self.assertIsNone(rate.compare("1/0"))
        counter = Checkpoint("slate", "three fixture samples", True, Comparator.ADVANCES)
        self.assertTrue(counter.compare((3, 4, 5)))
        self.assertFalse(counter.compare((3, 4, 4)))
        self.assertIsNone(counter.compare("3,4,5"))
        self.assertIsNone(Checkpoint("ready", "ready", True).compare(1))

    def test_documented_without_an_operator_is_not_executed(self):
        self.admit(self.library.claim(NDI), NDI.sources[0])
        review = self.library.review(NDI.id, NDI.revision, self.context())
        self.assertEqual((review.documentation, review.execution, review.eligibility),
                         (Documentation.DOCUMENTED, Execution.NOT_EXECUTED, Eligibility.REHEARSAL_ONLY))
        self.assertIn("Test status: NOT EXECUTED", render_private(review))
        self.assertIn("Fixture observations", render_private(review))
        self.assertIsNone(self.library.current(NDI.id, self.context()))
        self.assertEqual(evaluate(TUTORIALS, CASES).operator_tests_executed, 0)
        self.assertIsNone(self.library.current(NDI.id, self.context()))

    def test_live_status_requires_exact_authorized_reproduced_operator_log(self):
        self.admit(self.library.claim(NDI), NDI.sources[0])
        control = self.operator_run()
        self.assertIsNone(self.library.current(NDI.id, self.context(), runs=(control,)))
        misleading = replace(control, id="vendor-note")
        self.admit(misleading.claim(), misleading.source)
        rejected = self.library.review(NDI.id, NDI.revision, self.context(), runs=(misleading,))
        self.assertEqual(rejected.execution, Execution.NOT_EXECUTED)

        real_log = self.operator_run("real-control")
        self.admit(real_log.claim(), real_log.source, SourceKind.REPRODUCED_TEST)
        current = self.library.current(NDI.id, self.context(), runs=(real_log,))
        self.assertIsNotNone(current)
        self.assertEqual(current.execution, Execution.OPERATOR_PASSED)
        self.assertEqual(current.operator_references[0].authority, SourceKind.REPRODUCED_TEST)
        self.assertIsNone(self.library.current(NDI.id, self.context(operators=frozenset()), runs=(real_log,)))
        altered = replace(real_log, observations=FAIL)
        self.assertIsNone(self.library.current(NDI.id, self.context(), runs=(altered,)))
        own = self.operator_run("own", operator=EDITOR)
        self.admit(own.claim(), own.source, SourceKind.REPRODUCED_TEST)
        self.assertIsNone(self.library.current(NDI.id, self.context(operators=frozenset({EDITOR})), runs=(own,)))

    def test_latest_failed_operator_run_and_missing_recovery_do_not_pass(self):
        self.admit(self.library.claim(NDI), NDI.sources[0])
        good = self.operator_run("pass")
        bad = self.operator_run("fail", observations=FAIL)
        for run in (good, bad):
            self.admit(run.claim(), run.source, SourceKind.REPRODUCED_TEST)
        review = self.library.review(NDI.id, NDI.revision, self.context(), runs=(good, bad))
        self.assertEqual(review.execution, Execution.OPERATOR_FAILED)
        self.assertIn("operator_test_failed", review.reasons)
        self.assertIsNone(self.library.current(NDI.id, self.context(), runs=(bad, good)))
        trace = rehearse(NDI, dict(FAIL) | {"mode-detail": True})
        self.assertEqual(trace.outcome, Outcome.STOPPED)
        self.assertIn(("restored-copy", None), trace.checkpoints)

    def test_software_release_firmware_sources_and_dates_invalidate_without_guessing(self):
        self.admit(self.library.claim(NDI), NDI.sources[0])
        run = self.operator_run()
        self.admit(run.claim(), run.source, SourceKind.REPRODUCED_TEST)
        app = NDI.rig.software[0]
        gear = NDI.rig.hardware[0]
        software_change = replace(NDI.rig, software=(replace(app, release=replace(app.release, version="2.4.2")),))
        hardware_change = replace(NDI.rig, hardware=(replace(gear, firmware="fw-1.7"),))
        for rig, reason in ((software_change, "software_release_or_environment_changed"),
                            (hardware_change, "hardware_revision_or_firmware_changed")):
            with self.subTest(reason=reason):
                review = self.library.review(NDI.id, NDI.revision, self.context(rig=rig), runs=(run,))
                self.assertEqual(review.eligibility, Eligibility.HISTORICAL)
                self.assertIn(reason, review.reasons)
                self.assertIsNone(self.library.current(NDI.id, self.context(rig=rig), runs=(run,)))
        key = NDI.sources[0].key.series
        for changes, reason in (
            ({"state": ResourceState.OFFLINE}, "resource_offline"),
            ({"state": ResourceState.BROKEN}, "resource_broken"),
            ({"key": replace(NDI.sources[0].key, revision="r2")}, "source_revision_changed"),
            ({"snapshot_sha256": "a" * 64}, "source_revision_changed"),
        ):
            with self.subTest(reason=reason):
                inventory = self.resources | {key: replace(self.resources[key], **changes)}
                packet = self.library.review(NDI.id, NDI.revision, self.context(resources=inventory), runs=(run,))
                self.assertIn(reason, packet.reasons)
                self.assertEqual(packet.eligibility, Eligibility.REVIEW_REQUIRED)
        expired = self.library.review(NDI.id, NDI.revision, self.context(on=START + timedelta(days=90)), runs=(run,))
        self.assertIn("documentation_review_expired", expired.reasons)
        self.assertEqual(expired.eligibility, Eligibility.REVIEW_REQUIRED)

    def test_explicit_historical_revision_stays_retrievable_after_new_release_review(self):
        self.admit(self.library.claim(NDI), NDI.sources[0])
        old_run = self.operator_run()
        self.admit(old_run.claim(), old_run.source, SourceKind.REPRODUCED_TEST)
        app = NDI.rig.software[0]
        new_rig = replace(NDI.rig, software=(replace(app, release=replace(app.release, version="2.5.0")),))
        new = replace(NDI, revision="r2", previous="r1", rig=new_rig)
        library = TutorialLibrary((new, NDI))
        self.admit(library.claim(new), new.sources[0])
        self.assertIsNone(library.current(NDI.id, self.context(), runs=(old_run,)))
        self.assertIsNone(library.current(NDI.id, self.context(rig=new_rig), runs=(old_run,)))
        self.assertEqual(library.revisions_for(NDI.id, NDI.rig), ("r1",))
        history = library.review(NDI.id, "r1", self.context(rig=new_rig), runs=(old_run,))
        self.assertEqual((history.documentation, history.eligibility), (Documentation.DOCUMENTED, Eligibility.HISTORICAL))
        self.assertIn(NDI.title, render_private(history))
        self.assertIn("tutorial_superseded", history.reasons)

    def test_withdrawn_evidence_and_unrelated_rights_hide_the_procedure(self):
        self.admit(self.library.claim(NDI), NDI.sources[0])
        run = self.operator_run()
        self.admit(run.claim(), run.source, SourceKind.REPRODUCED_TEST)
        bad_scope = self.requests | {NDI.sources[0].key: self.requests[run.source.key]}
        bound = self.library.review(NDI.id, NDI.revision, self.context(source_requests=bad_scope), runs=(run,))
        self.assertIsNone(bound.tutorial)
        self.assertNotIn(NDI.title, render_private(bound))
        self.journal.withdraw_source(NDI.sources[0].key, reviewer=EDITOR, reason="Synthetic source withdrawal.")
        revoked = self.library.review(NDI.id, NDI.revision, self.context(), runs=(run,))
        self.assertIsNone(revoked.tutorial)
        self.assertEqual(revoked.references, ())
        with self.assertRaisesRegex(ValueError, "private_tutorial_view_required"):
            self.context(scope=replace(SCOPE, platform="public"))

    def test_contracts_and_fixture_round_trips_reject_forged_test_status(self):
        root = Path(__file__).parents[1] / "contracts"
        schemas = {key: json.loads((root / f"{key}.schema.json").read_bytes())
                   for key in ("software-catalog", "tutorial", "rehearsal-case")}
        registry = Registry().with_resources((value["$id"], Resource.from_contents(value)) for value in schemas.values())
        for name, up, down, values in (
            ("tutorial", pack, parse_tutorial, TUTORIALS),
            ("rehearsal-case", pack, parse_case, CASES),
        ):
            schema = schemas[name]
            Draft202012Validator.check_schema(schema)
            check = Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())
            for value in values:
                data = up(value)
                check.validate(json.loads(data))
                self.assertEqual(down(data), value)
        self.assertEqual(pack(parse_tutorial((FIXTURES / "ndi-handoff.json").read_bytes())),
                         (FIXTURES / "ndi-handoff.json").read_bytes())
        self.assertEqual(pack(parse_case((FIXTURES / "ndi-dropped-feed.json").read_bytes())),
                         (FIXTURES / "ndi-dropped-feed.json").read_bytes())
        forgery = json.loads(pack(TUTORIALS[0])) | {"execution": "operator_passed"}
        with self.assertRaisesRegex(ValueError, "invalid_tutorial_fields"):
            parse_tutorial(json.dumps(forgery).encode())
        with self.assertRaisesRegex(ValueError, "duplicate_tutorial_field"):
            parse_tutorial(b'{"schema_version":1,"schema_version":1}')

    def test_invalid_branch_and_fallback_cannot_enter_evaluator(self):
        first, second = NDI.branches
        with self.assertRaisesRegex(ValueError, "cyclic_tutorial_diagnostic"):
            replace(NDI, branches=(first, replace(second, on_match=first.id)))
        with self.assertRaisesRegex(ValueError, "unknown_tutorial_diagnostic"):
            replace(NDI, branches=(first, replace(second, on_match="unknown")))
        with self.assertRaisesRegex(ValueError, "hold_fallback_required"):
            replace(NDI, recovery=(NDI.recovery[0], replace(NDI.recovery[1], action=RecoveryAction.RESTORE_COPY)))
