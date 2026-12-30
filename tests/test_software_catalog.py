"""Public synthetic fixtures for the versioned software and evidence boundary."""

from dataclasses import replace
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from jsonschema import Draft202012Validator, FormatChecker

from vjsmag.decision_journal import ArtifactKind, ArtifactRevision, DecisionJournal, ReviewerRole
from vjsmag.lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from vjsmag.software import (
    AnswerStatus, Basis, Catalog, Deployment, Edition, Environment, Facet, Fact, Label, Product, Question, Release,
    ReleaseKey, version_order,
)
from vjsmag.software_coverage import COVERAGE, CoverageState
from vjsmag.software_import import load_environment, parse_catalog

ROOT = Path(__file__).parent
FIXTURES = ROOT / "fixtures" / "software"
DAY = date(2026, 3, 10)
NOW = datetime(2026, 3, 10, tzinfo=timezone.utc)
REVIEWERS = {"fixture-editor": frozenset({ReviewerRole.EVIDENCE})}
OLD = ReleaseKey("prisma", "live", "7.9")
NEW = replace(OLD, version="7.22")
ENV = Environment("FixtureOS", "4.2", "fixture64", Deployment.STANDALONE)
SCOPE = Question(OLD, ENV, Facet.WORKFLOW, "dual-output")
PRODUCT = Product("prisma", (Label("Prisma", "en"),), (
    Edition("live", (Label("Live", "en"),)), Edition("starter", (Label("Starter", "en"),)),
), "https://prisma.example.invalid/")
FACT = Fact("manual-r1", SCOPE, Basis.OFFICIAL, True, "Fixture dual output is available.",
            date(2025, 8, 3), date(2026, 9, 1))


def catalog(*facts: Fact) -> Catalog:
    return Catalog((PRODUCT,), (
        Release(OLD, date(2025, 2, 1)), Release(NEW, date(2025, 7, 1)),
        Release(replace(OLD, edition="starter"), date(2025, 2, 1)),
    ), facts)


def review(journal, fact, kind, *, finding=Finding.SUPPORTS, add_claim=True, claim=None):
    statement = fact.claim() if claim is None else claim
    source = RevisionKey("fixture-docs", f"{fact.statement}-{kind.value}-{finding.value}", "r1")
    passage = "Synthetic located test or manual record."
    snapshot = sha256(passage.encode()).hexdigest()
    journal.add_source(SourceRevision(
        source, f"https://prisma.example.invalid/{source.identifier}", kind, "fixture author", snapshot, "en",
        product_version=fact.scope.release.version,
    ), reviewer="fixture-editor")
    evidence = journal.add_evidence(EvidenceRecord(
        EvidenceKey(source, "fixture.txt", "fixture-editor", "synthetic", 1, "sample"),
        Locator(LocatorKind.HEADING, "Fixture routing", 0, len(passage)), passage,
    ), reviewer="fixture-editor")
    if add_claim:
        journal.add_claim(statement, reviewer="fixture-editor")
    journal.add_review(Review(
        source.identifier, statement.key, evidence, finding, Confidence.HIGH, "Synthetic review.",
    ), reviewer="fixture-editor")
    return source


class SoftwareCatalogTests(unittest.TestCase):
    def open_journal(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        journal = DecisionJournal(Path(scratch.name), reviewers=REVIEWERS, clock=lambda: NOW)
        self.addCleanup(journal.close)
        return journal

    def test_numeric_and_semantic_precedence_does_not_change_exact_release_identity(self):
        versions = ("7.22", "7.9", "8.0.0-rc.11", "8.0.0-rc.2", "8.0.0-alpha", "8.0.0")
        self.assertEqual(sorted(versions, key=version_order),
                         ["7.9", "7.22", "8.0.0-alpha", "8.0.0-rc.2", "8.0.0-rc.11", "8.0.0"])
        self.assertEqual(version_order("7.22.0+build"), version_order("7.22"))
        self.assertNotEqual(NEW, replace(NEW, version="7.22.0+build"))
        self.assertEqual(replace(NEW, version="6000.0.25f1").version, "6000.0.25f1")
        for value in ("7.09", "1.0.0-03", "6000.0.25f1"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "unsupported_version_order"):
                version_order(value)

    def test_renamed_and_reused_edition_labels_are_resolved_at_release_date(self):
        index = parse_catalog((FIXTURES / "catalog.json").read_bytes())
        self.assertEqual(index.edition_for("prisma", "Stage", "en", "7.9"), OLD)
        self.assertIsNone(index.edition_for("prisma", "Live", "en", "7.9"))
        self.assertEqual(index.edition_for("prisma", "LIVE", "en", "7.22"), NEW)
        self.assertEqual(index.edition_for("prisma", "Stage", "en", "7.22"), replace(NEW, edition="starter"))
        self.assertEqual(index.products_named("Taller Prisma", "es", on=DAY)[0].id, "prisma")
        self.assertEqual(index.products_named("Taller Prisma", "en", on=DAY), ())

    def test_documented_answer_requires_exact_current_environment_and_edition(self):
        index = catalog(FACT)
        journal = self.open_journal()
        review(journal, FACT, SourceKind.OFFICIAL_DOCUMENTATION)
        answer = index.answer(SCOPE, on=DAY, journal=journal)
        self.assertEqual(answer.status, AnswerStatus.DOCUMENTED)
        self.assertTrue(answer.supported)
        self.assertEqual(answer.observations[0].citations[0].locator.anchor, "Fixture routing")
        self.assertTrue(index.is_current(answer, on=DAY, journal=journal))
        for scope in (
            replace(SCOPE, release=NEW),
            replace(SCOPE, release=replace(OLD, edition="starter")),
            replace(SCOPE, release=replace(OLD, version="7.9.0")),
            replace(SCOPE, environment=replace(ENV, os_version="4.3")),
            replace(SCOPE, environment=replace(ENV, hardware=("GPU Fixture-3",))),
            replace(SCOPE, environment=Environment("FixtureOS", "4.2", "fixture64", Deployment.PLUGIN, "Host", "3.1")),
        ):
            with self.subTest(scope=scope):
                self.assertIsNone(index.answer(scope, on=DAY, journal=journal).supported)
        self.assertFalse(index.is_current(answer, on=DAY, journal=journal, scope=replace(SCOPE, release=NEW)))

    def test_conflicting_manuals_prevent_answer_and_keep_exact_citations(self):
        opposing = replace(FACT, statement="manual-r2", supported=False, value="Fixture dual output is unavailable.")
        journal = self.open_journal()
        review(journal, FACT, SourceKind.OFFICIAL_DOCUMENTATION)
        review(journal, opposing, SourceKind.OFFICIAL_DOCUMENTATION)
        answer = catalog(FACT, opposing).answer(SCOPE, on=DAY, journal=journal)
        self.assertEqual(answer.status, AnswerStatus.CONFLICT)
        self.assertIsNone(answer.supported)
        self.assertEqual(len(answer.observations), 2)
        self.assertEqual({item.citations[0].source.identifier for item in answer.observations}, {
            "manual-r1-official_documentation-supports", "manual-r2-official_documentation-supports",
        })
        self.assertIsNone(answer.dependency)

    def test_explicit_contradiction_on_one_statement_preserves_both_locators(self):
        journal = self.open_journal()
        review(journal, FACT, SourceKind.OFFICIAL_DOCUMENTATION)
        review(journal, FACT, SourceKind.MANUFACTURER, finding=Finding.CONTRADICTS, add_claim=False)
        answer = catalog(FACT).answer(SCOPE, on=DAY, journal=journal)
        self.assertEqual(answer.status, AnswerStatus.CONFLICT)
        self.assertEqual(len(answer.observations[0].citations), 1)
        self.assertEqual(len(answer.observations[0].contradictions), 1)

    def test_report_and_vendor_claim_cannot_be_promoted_to_executed_test(self):
        journal = self.open_journal()
        report = replace(FACT, basis=Basis.REPORTED, statement="forum")
        asserted_test = replace(FACT, basis=Basis.TESTED, statement="claimed-test")
        review(journal, report, SourceKind.COMMUNITY)
        review(journal, asserted_test, SourceKind.OFFICIAL_DOCUMENTATION)
        answer = catalog(report, asserted_test).answer(SCOPE, on=DAY, journal=journal)
        self.assertEqual(answer.status, AnswerStatus.REPORTED)
        self.assertIsNone(answer.supported)
        self.assertEqual(tuple(item.fact for item in answer.observations), (report,))
        executed = replace(asserted_test, statement="lab")
        review(journal, executed, SourceKind.REPRODUCED_TEST)
        answer = catalog(report, executed).answer(SCOPE, on=DAY, journal=journal)
        self.assertEqual(answer.status, AnswerStatus.TESTED)
        self.assertTrue(answer.supported)

    def test_outdated_instructions_and_withdrawals_invalidate_answers(self):
        journal = self.open_journal()
        source = review(journal, FACT, SourceKind.MANUFACTURER)
        index = catalog(FACT)
        saved = index.answer(SCOPE, on=DAY, journal=journal)
        artifact = ArtifactRevision(ArtifactKind.SUGGESTION, RevisionKey("software", "fixture-answer", "r1"))
        journal.track(artifact, saved.receipts, reviewer="fixture-editor")
        self.assertEqual(journal.invalidations(), ())
        self.assertFalse(index.is_current(saved, on=FACT.review_by, journal=journal))
        self.assertEqual(index.answer(SCOPE, on=FACT.review_by, journal=journal).reason, "review_window_unavailable")
        journal.withdraw_source(source, reviewer="fixture-editor", reason="Synthetic correction.")
        self.assertFalse(index.is_current(saved, on=DAY, journal=journal))
        self.assertEqual([item.artifact for item in journal.invalidations()], [artifact])
        self.assertIsNone(index.answer(SCOPE, on=DAY, journal=journal).supported)

    def test_missing_primary_or_mismatched_review_yields_no_compatibility_answer(self):
        index = catalog(FACT)
        journal = self.open_journal()
        self.assertEqual(index.answer(SCOPE, on=DAY).reason, "review_journal_required")
        self.assertEqual(index.answer(SCOPE, on=DAY, journal=journal).reason, "primary_documentation_or_test_required")
        wrong = replace(FACT.claim(), text="A different technical claim.")
        review(journal, FACT, SourceKind.OFFICIAL_DOCUMENTATION, claim=wrong)
        self.assertIsNone(index.answer(SCOPE, on=DAY, journal=journal).supported)
        corrected = replace(FACT, value="A corrected fixture claim.")
        self.assertNotEqual(FACT.claim().key.id, corrected.claim().key.id)
        self.assertIsNone(catalog(corrected).answer(SCOPE, on=DAY, journal=journal).supported)

    def test_exact_documented_withdrawal_of_os_support_is_not_inferred_from_omission(self):
        journal = self.open_journal()
        question = replace(SCOPE, release=NEW, facet=Facet.OS, topic="fixture-os")
        fact = replace(FACT, scope=question, supported=False, value="FixtureOS is unsupported in this release.")
        review(journal, fact, SourceKind.OFFICIAL_DOCUMENTATION)
        index = catalog(fact)
        self.assertIs(index.answer(question, on=DAY, journal=journal).supported, False)
        self.assertIsNone(index.answer(replace(question, release=OLD), on=DAY, journal=journal).supported)
        outcomes = index.release_answers("prisma", "live", ENV, Facet.OS, "fixture-os", on=DAY, journal=journal)
        self.assertEqual([(answer.scope.release, answer.supported) for answer in outcomes], [(OLD, None), (NEW, False)])

    def test_diff_distinguishes_changed_from_unrecorded(self):
        index = parse_catalog((FIXTURES / "catalog.json").read_bytes())
        env = load_environment(FIXTURES / "environment.json")
        self.assertEqual({item.topic: item.kind for item in index.diff(OLD, NEW, env)},
                         {"dual-output": "changed", "legacy-presets": "unrecorded", "new-cue-format": "added"})
        with self.assertRaisesRegex(ValueError, "unknown_release"):
            index.diff(OLD, replace(NEW, version="7.23"), env)

    def test_schema_and_import_reject_claimed_review_and_duplicate_keys(self):
        raw = (FIXTURES / "catalog.json").read_bytes()
        bundle = json.loads(raw)
        schema = json.loads((ROOT.parent / "contracts" / "software-catalog.schema.json").read_bytes())
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        self.assertTrue(validator.is_valid(bundle))
        candidate = parse_catalog(raw).facts_for(SCOPE)[0]
        self.assertEqual(candidate.claim().product_version, "7.9")
        self.assertIsNone(parse_catalog(raw).answer(SCOPE, on=DAY).supported)
        bundle["facts"][0]["human_reviewed"] = True
        self.assertFalse(validator.is_valid(bundle))
        with self.assertRaisesRegex(ValueError, "invalid_software_import_fields"):
            parse_catalog(json.dumps(bundle).encode())
        with self.assertRaisesRegex(ValueError, "duplicate_software_import_field"):
            parse_catalog(b'{"schema_version":1,"schema_version":1}')
        with self.assertRaisesRegex(ValueError, "duplicate_catalog_key"):
            Catalog(iter((PRODUCT, replace(PRODUCT, official_site=None))), (), ())
        with self.assertRaisesRegex(ValueError, "duplicate_or_unbound_statement"):
            catalog(FACT, replace(FACT, value="Conflicting revision under the same statement key."))
        with self.assertRaisesRegex(ValueError, "versioned_host_required"):
            Environment("FixtureOS", "4.2", "fixture64", Deployment.PLUGIN)

    def test_named_coverage_has_explicit_seed_unknowns_and_full_queue(self):
        records = {record.product.id: record for record in COVERAGE}
        self.assertEqual(set(records), {
            "resolume", "touchdesigner", "madmapper", "vdmx", "notch", "synesthesia", "modul8",
            "heavym", "nestdrop", "obs", "blender", "unreal", "unity", "max", "processing", "p5js",
            "openframeworks", "cinder", "hydra", "glsl", "webgl", "webgpu", "custom_tools",
        })
        self.assertEqual({key for key, record in records.items() if record.state is CoverageState.SEED_PENDING},
                         {"resolume", "touchdesigner", "madmapper"})
        self.assertTrue(all(record.verified_version is None for record in records.values()))
        self.assertEqual([edition.id for edition in records["resolume"].product.editions], ["arena", "avenue"])
