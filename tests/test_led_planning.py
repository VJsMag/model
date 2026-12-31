"""Exact signal arithmetic, topology faults and private evidence boundaries for #42."""

from dataclasses import asdict, replace
from datetime import datetime, timezone
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.led_evidence import documented_plan, exact_json, profile_claim
from vjsmag.led_faults import CabinetStatus, Snapshot, State, diagnose
from vjsmag.led_fixtures import CLOCK, MODE, baseline, scenarios, signal_report, wall
from vjsmag.led_planning import Severity, estimate, panel_layout
from vjsmag.led_types import Address, Mode, Raster, Role
from vjsmag.lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from vjsmag.signal_budget import Sampling
from vjsmag.signal_types import Clock, ClockMethod


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.plan = wall()

    def test_exact_payload_and_wire_headroom_exclude_pwm_refresh(self):
        signal = estimate(self.plan)
        self.assertEqual(signal.status, "estimated_from_declared_inputs")
        self.assertEqual({(item.code, item.severity) for item in signal.findings},
                         {("redundancy_shares_failure_domain", Severity.WARNING)})
        self.assertEqual(signal.canvas.effective_pixels, 165_888)
        self.assertEqual(signal.canvas.blank_pixels, 0)
        feed = signal.feeds[0]
        self.assertEqual(feed.active_bit_s, Fraction(298_598_400_000, 1001))
        self.assertEqual(feed.wire_bit_s, Fraction(37_415_800_000, 91))
        self.assertEqual(feed.spare_wire_bit_s, 500_000_000 - feed.wire_bit_s)
        run = signal.runs[0]
        self.assertEqual(run.active_bit_s, Fraction(119_439_360_000, 1001))
        self.assertEqual(run.wire_bit_s, Fraction(22_394_880_000, 143))
        self.assertEqual((run.spare_cabinets, run.spare_pixels), (1, 17_056))
        self.assertEqual(signal.processors[0].spare_mapped_pixels, 14_112)
        self.assertEqual(signal.processors[0].spare_output_ports, 1)
        self.assertEqual(len(signal.paths), 16)

    def test_panel_layout_pitch_blank_pixels_and_spares(self):
        cabinet = self.plan.cabinets[0]
        layout = panel_layout(Raster(700, 200), cabinet.profile, Fraction(1, 10))
        self.assertEqual((layout.columns, layout.rows, layout.spare_cabinets), (4, 2, 1))
        self.assertEqual(layout.excess_pixels, 25_888)
        self.assertEqual((layout.nominal_width_mm, layout.nominal_height_mm), (1920, 540))
        unknown = panel_layout(Raster(1, 1), replace(cabinet.profile, pitch_mm_x=None), Fraction(0))
        self.assertIsNone(unknown.nominal_width_mm)
        self.assertEqual(unknown.nominal_height_mm, 270)
        cropped = estimate(replace(self.plan, cabinets=(replace(cabinet, x=96), *self.plan.cabinets[1:])))
        self.assertEqual(cropped.canvas.effective_pixels, 165_888 - 96 * 108)
        self.assertEqual(cropped.canvas.blank_pixels, 96 * 108)
        self.assertEqual(cropped.canvas.cabinet_pixels, 165_888)
        self.assertIn("cabinet_canvas_overlap", {x.code for x in cropped.findings})
        with self.assertRaisesRegex(ValueError, "chroma_requires_even_width"):
            Mode(Raster(191, 108), Fraction(60), 8, Sampling.YUV_422)

    def test_capacity_limits_block_and_missing_limits_abstain(self):
        first, second = self.plan.processors
        profile = first.profile
        port, *other_ports = profile.outputs
        restricted = replace(port, limits=replace(port.limits, max_pixels=80_000, max_cabinets=3,
                                                   max_wire_bit_s=Fraction(150_000_000)))
        changed = replace(self.plan, processors=(replace(first, profile=replace(
            profile, max_canvas=Raster(767, 300), max_mapped_pixels=150_000, outputs=(restricted, *other_ports))), second))
        report = estimate(changed)
        codes = {x.code for x in report.findings if x.severity is Severity.BLOCKED}
        self.assertTrue({"port_cabinet_limit_exceeded", "port_pixel_limit_exceeded", "port_wire_limit_exceeded",
                         "processor_canvas_limit_exceeded", "processor_mapped_pixel_limit_exceeded"} <= codes)
        self.assertEqual(report.runs[0].spare_pixels, -2944)
        backup = diagnose(changed, baseline(self.plan))
        self.assertTrue(all(x.status is CabinetStatus.BACKUP for x in backup.cabinets))
        run, *other_runs = self.plan.runs
        missing = replace(port, limits=replace(port.limits, max_cabinets=None))
        unknown = replace(self.plan, processors=(replace(first, profile=replace(profile, outputs=(missing, *other_ports))),
                                                  second),
                          runs=(replace(run, wire=replace(run.wire, basis="incomparable-rate-basis")), *other_runs))
        guess = estimate(unknown)
        self.assertIsNone(guess.runs[0].spare_cabinets)
        self.assertIsNone(guess.runs[0].spare_wire_bit_s)
        self.assertIn("port_wire_limit_basis_mismatch", {x.code for x in guess.findings})

    def test_declared_edid_color_genlock_and_invalid_topology(self):
        feed, alternate = self.plan.feeds
        changed = replace(self.plan, feeds=(replace(feed, edid=replace(feed.edid, modes=(replace(
            MODE, bits_per_component=8),), preferred=None)), alternate))
        self.assertIn("edid_mode_unsupported", {x.code for x in estimate(changed).findings})
        primary, secondary = changed.outputs
        swapped = replace(changed, outputs=(replace(primary, timing=replace(MODE, bits_per_component=12),
                                                     clock=Clock(ClockMethod.GENLOCK, "other", CLOCK.profile, CLOCK.rate_hz)),
                                            secondary))
        self.assertTrue({"signal_color_format_mismatch", "clock_domain_or_profile_mismatch"}
                        <= {x.code for x in estimate(swapped).findings})
        with self.assertRaisesRegex(ValueError, "feed_references_unknown_port"):
            estimate(replace(self.plan, feeds=(replace(feed, input_port="phantom"), alternate)))
        with self.assertRaisesRegex(ValueError, "duplicate_feed_endpoint_or_priority"):
            estimate(replace(self.plan, feeds=(feed, replace(alternate, server_output=feed.server_output))))

    def test_output_addresses_and_processor_canvas(self):
        run, *remaining = self.plan.runs
        bad_addresses = (Address(4, run.addresses[0].cabinet), *run.addresses[1:])
        duplicate = replace(self.plan, runs=(replace(run, addresses=bad_addresses), *remaining))
        self.assertIn("cabinet_address_slots_mismatch", {x.code for x in estimate(duplicate).findings})
        front, back = self.plan.processors
        bad_canvas = replace(self.plan, processors=(replace(front, window=replace(front.window, size=Raster(767, 216))), back))
        self.assertIn("incorrect_processor_canvas_raster", {x.code for x in estimate(bad_canvas).findings})
        unrouted = replace(self.plan, runs=tuple(item for item in self.plan.runs
                                                 if not (item.role is Role.PRIMARY and item.output_port == "out-1")))
        self.assertIn("missing_or_ambiguous_cabinet_route", {x.code for x in estimate(unrouted).findings})

    def test_fault_matrix_and_independence(self):
        cases = dict((item.reference, item) for item in scenarios(self.plan))
        for label, status, count, reason in (
            ("synthetic-complete-observation", CabinetStatus.PRIMARY, 8, None),
            ("primary-cabinet-addresses-swapped", CabinetStatus.BACKUP, 4, "observed_cabinet_addressing_mismatch"),
            ("wrong-primary-processor-raster", CabinetStatus.BACKUP, 8, "processor_raster_mismatch"),
            ("primary-processor-output-dropped", CabinetStatus.BACKUP, 4, "processor_output_dropped"),
            ("media-server-output-dropped", CabinetStatus.BACKUP, 8, "server_output_dropped"),
            ("primary-feed-failed", CabinetStatus.BACKUP, 8, "feed_failed"),
            ("input-refresh-60-vs-60000-over-1001", CabinetStatus.BACKUP, 8, "signal_refresh_mismatch"),
            ("optical-cabinet-refresh-mismatch", CabinetStatus.BACKUP, 4, "observed_panel_scan_refresh_or_depth_mismatch"),
            ("physical-cabinet-missing", CabinetStatus.DOWN, 1, "cabinet_missing"),
            ("both-controller-domains-down", CabinetStatus.DOWN, 8, "failure_domain_down"),
            ("shared-sync-distribution-down", CabinetStatus.DOWN, 8, "failure_domain_down"),
            ("no-observations", CabinetStatus.UNKNOWN, 8, "feed_observation_missing"),
        ):
            with self.subTest(case=label):
                report = diagnose(self.plan, cases[label])
                selected = [item for item in report.cabinets if item.status is status]
                self.assertEqual(len(selected), count)
                if reason:
                    self.assertTrue(all(reason in {finding.code for finding in item.findings} for item in selected))
        a, b = self.plan.outputs
        shared = replace(self.plan, outputs=(a, replace(b, failure_domain=a.failure_domain)), clock_failure_domain=None)
        self.assertIn("redundancy_shares_failure_domain", {item.code for item in estimate(shared).findings})
        lost = replace(baseline(shared), failed_domains=frozenset({a.failure_domain}))
        self.assertTrue(all(x.status is CabinetStatus.DOWN for x in diagnose(shared, lost).cabinets))
        with self.assertRaisesRegex(ValueError, "observation_references_unknown_equipment"):
            diagnose(self.plan, Snapshot("synthetic-stale-id", missing_cabinets=frozenset({"foreign-cabinet"})))

    def test_backup_input_on_same_processor_only_recovers_feed_failure(self):
        primary, _ = self.plan.processors
        server, alternate = self.plan.outputs
        source, feed = self.plan.feeds
        profile = primary.profile
        alternate_input = replace(profile.inputs[0], id="in-2")
        mapped = replace(self.plan,
                         outputs=(server, alternate),
                         processors=(replace(primary, profile=replace(profile, inputs=(*profile.inputs, alternate_input))),),
                         feeds=(source, replace(feed, processor=primary.id, input_port="in-2", priority=Role.BACKUP)),
                         runs=tuple(run for run in self.plan.runs if run.processor == primary.id))
        observed = baseline(mapped)
        first, second = observed.feeds
        lost_feed = replace(observed, feeds=(replace(first, state=State.FAILED), second))
        backup = diagnose(mapped, lost_feed)
        self.assertTrue(all(x.status is CabinetStatus.BACKUP and x.candidate.feed == feed.id for x in backup.cabinets))
        lost_processor = replace(observed, failed_domains=frozenset({primary.failure_domain}))
        self.assertTrue(all(x.status is CabinetStatus.DOWN for x in diagnose(mapped, lost_processor).cabinets))

    def test_schema_roundtrip_and_report_reproducibility(self):
        folder = Path(__file__).parents[1] / "contracts"
        plan = json.loads((folder / "led-plan.schema.json").read_text())
        obs = json.loads((folder / "led-observations.schema.json").read_text())
        registry = Registry().with_resource(plan["$id"], Resource.from_contents(plan))
        for schema, name, record in ((plan, "plan", self.plan), (obs, "snapshot", baseline(self.plan))):
            with self.subTest(schema=name):
                Draft202012Validator.check_schema(schema)
                validator = Draft202012Validator(schema, registry=registry)
                instance = json.loads(exact_json({"schema_version": 1, name: asdict(record)}))
                validator.validate(instance)
                instance[name]["approved"] = True
                self.assertFalse(validator.is_valid(instance))
        self.assertEqual(exact_json(signal_report()), exact_json(signal_report()))


class PrivateEvidenceTests(unittest.TestCase):
    def test_reviewer_exact_profile_primary_source_and_revocation(self):
        plan = wall()
        reviewer = "synthetic-human-reviewer"
        profiles = (plan.cabinets[0].profile, plan.outputs[0].profile, plan.processors[0].profile)
        with tempfile.TemporaryDirectory() as folder, DecisionJournal(
            Path(folder) / "decisions", reviewers={reviewer: frozenset({ReviewerRole.EVIDENCE})},
            clock=lambda: datetime(2026, 8, 1, tzinfo=timezone.utc),
        ) as journal:
            self.assertIsNone(documented_plan(plan, journal, can_view_source=lambda _: True).signal)
            permitted = set()
            sources = []
            for counter, profile in enumerate(profiles, 1):
                claim = profile_claim(profile)
                kind = SourceKind.SPECIALIST if counter == 1 else SourceKind.MANUFACTURER
                source = RevisionKey("fixture-led-sources", f"manual-{counter}", "edition-1")
                sources.append(source)
                journal.add_source(SourceRevision(source, f"urn:synthetic:manual-{counter}", kind, "Synthetic",
                                                  "a" * 64, "en", product_version=claim.product_version), reviewer=reviewer)
                journal.add_claim(claim, reviewer=reviewer)
                excerpt = "Synthetic specification for private-journal test."
                eid = journal.add_evidence(EvidenceRecord(
                    EvidenceKey(source, "synthetic-manual", "fixture", "fixture-r1", 1, "spec"),
                    Locator(LocatorKind.HEADING, "spec", 0, len(excerpt)), excerpt,
                ), reviewer=reviewer)
                journal.add_review(Review(f"review-{counter}", claim.key, eid, Finding.SUPPORTS,
                                          Confidence.HIGH, "Synthetic operator review"), reviewer=reviewer)
                permitted.add(source)
            def assess(value):
                return documented_plan(value, journal, can_view_source=permitted.__contains__)

            weak = assess(plan)
            self.assertIsNone(weak.signal)
            self.assertIn("primary_documentation_required", {x.status for x in weak.review})
            claim = profile_claim(profiles[0])
            source = replace(sources[0], revision="edition-2")
            journal.add_source(SourceRevision(source, "urn:synthetic:manual-1-replaced", SourceKind.OFFICIAL_DOCUMENTATION,
                                              "Synthetic", "b" * 64, "en", product_version=claim.product_version,
                                              supersedes="edition-1"), reviewer=reviewer, reason="Revised synthetic source")
            journal.withdraw_review("review-1", reviewer=reviewer, reason="Replace the stale source review")
            eid = journal.add_evidence(EvidenceRecord(
                EvidenceKey(source, "synthetic-manual", "fixture", "fixture-r2", 1, "spec"),
                Locator(LocatorKind.PAGE, "load table", 0, 4, 3), "test"), reviewer=reviewer)
            journal.add_review(Review("review-replacement", claim.key, eid, Finding.SUPPORTS,
                                      Confidence.HIGH, "Synthetic reviewed load table"), reviewer=reviewer)
            self.assertIn("source_view_permission_required", {x.status for x in assess(plan).review})
            permitted.add(source)
            self.assertEqual(assess(plan).status, "documented_inputs_estimate_only")
            self.assertEqual(assess(plan).signal.canvas.effective_pixels, 165_888)
            for changed in (replace(profiles[0], pitch_mm_x=Fraction(3)),
                            replace(profiles[0], revision=replace(profiles[0].revision, firmware="receiver-4"))):
                revised = replace(plan, cabinets=tuple(replace(item, profile=changed) for item in plan.cabinets))
                self.assertIsNone(assess(revised).signal)
                self.assertIn("claim_mismatch", {x.status for x in assess(revised).review})
            later = replace(profiles[0], revision=replace(profiles[0].revision, firmware="receiver-4"))
            self.assertNotEqual(profile_claim(later).key.series, profile_claim(profiles[0]).key.series)
            unknown = replace(profiles[0], revision=replace(profiles[0].revision, firmware=None))
            revised = replace(plan, cabinets=tuple(replace(item, profile=unknown) for item in plan.cabinets))
            self.assertEqual(assess(revised).status, "device_revision_unknown")
            journal.withdraw_source(source, reviewer=reviewer, reason="Synthetic withdrawal")
            self.assertIn("source_withdrawn", {x.status for x in assess(plan).review})
            self.assertIsNone(assess(plan).signal)
