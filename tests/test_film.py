"""Exact production math, metadata-only handoffs and synthetic evidence boundaries."""

from dataclasses import replace
from datetime import date, datetime, timezone
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.film_budget import (
    Bitrate, PlaybackObservation, RateBasis, RateScope, TimedStream, active_picture_rate, average_file_rate, image_storage,
    packed_pcm_rate, playback_estimate, storage_plan,
)
from vjsmag.film_craft import (
    PRACTICES, AxisSide, CutIntent, Illuminance, ScreenDirection, Topic, check_cut, exposure_change, lens_framing,
    light_balance, shutter_seconds,
)
from vjsmag.film_evidence import Specification, SpecificationKind, reviewed_specification
from vjsmag.film_fixtures import (
    EXPOSURE, LENS, MASTER, PCM, PLATES, RATE_23976, RATE_2997, RATE_5994, SHOW, TARGETS, VIDEO,
    evaluation, production_briefs, rev, scenarios,
)
from vjsmag.film_formats import (
    Alpha, AudioPolicy, Cadence, CaptureFormat, Container, Handoff, HandoffRole, ImageSequence, ImageType, Raster,
    SequenceEntry, check_handoff,
)
from vjsmag.film_timing import (
    Conform, FrameSpan, Rounding, SyncMarker, TimecodeRate, TimecodeStart, conform_frames, frame_count, seconds_for_frames,
    sync_estimate,
)
from vjsmag.lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)


class TimingTests(unittest.TestCase):
    def test_df_independent_reference_first_two_tenth_minute_windows(self):
        for rate, nominal, skipped in ((RATE_2997, 30, 2), (RATE_5994, 60, 4)):
            with self.subTest(fps=rate):
                mode = TimecodeRate(rate, True)
                labels = (f"00:{minute:02d}:{second:02d};{frame:02d}"
                          for minute in range(20) for second in range(60) for frame in range(nominal)
                          if not (minute % 10 and second == 0 and frame < skipped))
                for index, label in enumerate(labels):
                    self.assertEqual(mode.parse(label), index)
                    self.assertEqual(mode.format(index), label)
                self.assertEqual(mode.parse("01:00:00;00"), 107_892 if nominal == 30 else 215_784)
                self.assertEqual(mode.parse(f"23:59:59;{nominal - 1:02d}"), mode.frames_per_cycle - 1)
                self.assertEqual(mode.frames_per_cycle, 2_589_408 if nominal == 30 else 5_178_816)
                with self.assertRaisesRegex(ValueError, "explicit_day_rollover"):
                    mode.format(mode.frames_per_cycle)

    def test_label_validation_and_explicit_day_address(self):
        mode = TimecodeRate(RATE_2997, True)
        for label in ("00:01:00;00", "00:01:00;01", "01:01:00;01"):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "skipped_drop_frame_label"):
                mode.parse(label)
        for label in ("00:01:00:02", "24:00:00;00", "00:00:60;00", "00:00:00;30"):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "fields_or_separator"):
                mode.parse(label)
        second_day = TimecodeStart(mode, "00:00:00;01", "synthetic-axis", cycle=1)
        self.assertEqual(second_day.frame_address, 2_589_409)
        with self.assertRaisesRegex(ValueError, "drop_frame_undefined"):
            TimecodeRate(RATE_23976, True)
        for fps in (Fraction(24), RATE_23976, Fraction(25), RATE_2997, RATE_5994):
            ndf = TimecodeRate(fps, False)
            self.assertEqual(ndf.format(ndf.parse("20:55:19:21")), "20:55:19:21")
        self.assertEqual(seconds_for_frames(86_400, RATE_23976), Fraction(18_018, 5))

    def test_duration_rounding_and_conform_are_explicit(self):
        with self.assertRaisesRegex(ValueError, "duration_requires_fractional_frame"):
            frame_count(1, RATE_23976, Rounding.EXACT)
        self.assertEqual(frame_count(1, RATE_23976, Rounding.COVER), 24)
        self.assertEqual(frame_count(1, RATE_23976, Rounding.COMPLETE), 23)
        self.assertEqual(frame_count(Fraction(3, 48), 24, Rounding.NEAREST), 2)
        plan = conform_frames(25, 25, RATE_23976, Conform.KEEP_DURATION, rounding=Rounding.COVER)
        self.assertEqual(plan.output_frames, 24)
        self.assertEqual(plan.rounding_error_s, Fraction(1, 1000))
        self.assertEqual(plan.audio_duration_action, "review_end_trim_or_pad")
        replay = conform_frames(24, RATE_23976, 24, Conform.REINTERPRET)
        self.assertEqual((replay.source_duration_s, replay.output_duration_s), (Fraction(1001, 1000), 1))
        self.assertEqual(replay.audio_duration_action, "retime_or_edit_audio_explicitly")

    def test_sync_classification_and_bad_anchors(self):
        tolerances = {"clock_reference": "synthetic-clock", "offset_tolerance_s": Fraction(1, 50),
                      "drift_tolerance_s": Fraction(1, 100)}
        paired = (SyncMarker("head", Fraction(1), Fraction(21, 20)), SyncMarker("tail", Fraction(101), Fraction(101, 1)))
        drift = sync_estimate(paired, **tolerances)
        self.assertEqual((drift.status, drift.first_audio_minus_picture_s, drift.slope_ppm),
                         ("offset_and_drift", Fraction(1, 20), -500))
        stable = sync_estimate((replace(paired[0], audio_s=Fraction(1)), paired[1]), **tolerances)
        self.assertEqual(stable.status, "within_declared_tolerances")
        with self.assertRaisesRegex(ValueError, "must_increase"):
            sync_estimate(tuple(reversed(paired)), **tolerances)
        with self.assertRaisesRegex(ValueError, "distinct_sync_anchors"):
            sync_estimate((paired[0],), **tolerances)


class FormatAndPlanningTests(unittest.TestCase):
    def test_complete_metadata_and_unknown_are_distinct(self):
        self.assertEqual(check_handoff(MASTER, SHOW).status, "matches_declared_metadata")
        no_observation = replace(MASTER, format=replace(MASTER.format, container=None, audio=None, audio_presence_known=False),
                                 timecode=None, frames=None)
        result = check_handoff(no_observation, SHOW)
        self.assertEqual(result.status, "insufficient_metadata")
        self.assertTrue({"container", "audio.present", "timecode.drop_frame", "frames", "program_frames"}
                        <= {item.field for item in result.differences})
        wrong_mode = replace(MASTER, format=replace(MASTER.format, audio=None))
        self.assertEqual(check_handoff(wrong_mode, SHOW).status, "metadata_mismatch")
        self.assertEqual(check_handoff(wrong_mode, replace(SHOW, audio_policy=AudioPolicy.OPTIONAL)).status,
                         "matches_declared_metadata")
        both = replace(MASTER, format=CaptureFormat(Container.MP4, replace(VIDEO, colour=None), PCM))
        self.assertEqual(check_handoff(both, SHOW).status, "metadata_mismatch")
        self.assertIn("container", {x.field for x in check_handoff(both, SHOW).differences})
        self.assertEqual(check_handoff(MASTER, replace(SHOW, expected_program_frames=721)).differences[0].field,
                         "program_frames")
        with self.assertRaisesRegex(ValueError, "matching_constant_rate"):
            replace(MASTER, format=replace(MASTER.format, video=replace(VIDEO, cadence=Cadence.VARIABLE)))

    def test_sequence_inventory_and_storage_use_declared_frame_range(self):
        span = FrameSpan(1001, 1004)
        manifest = ImageSequence("plate", ImageType.EXR, 5, span,
                                 (SequenceEntry(1003, 200), SequenceEntry(1001, 100), SequenceEntry(1002, 300)))
        self.assertEqual(manifest.filename(1001), "plate.01001.exr")
        self.assertEqual(manifest.reconcile().bytes_total, 600)
        self.assertEqual(manifest.reconcile().status, "inventory_matches")
        copied = image_storage(span.count, Fraction(399, 2), copies=2, average_reference="synthetic measured mean")
        self.assertEqual(copied.bytes_total, 1198)
        self.assertIsNone(image_storage(span.count, None, copies=1, average_reference="missing").bytes_total)
        missing = replace(manifest, inventory=None)
        self.assertEqual(missing.reconcile().status, "inventory_unobserved")
        self.assertIsNone(missing.reconcile().bytes_total)
        extreme = ImageSequence("long", ImageType.PNG, 12, FrameSpan(0, 10**10), ())
        self.assertEqual(extreme.reconcile().gaps, (FrameSpan(0, 10**10),))
        with self.assertRaisesRegex(ValueError, "portable_media_identifier_required"):
            replace(manifest, stem="../private")
        with self.assertRaisesRegex(ValueError, "sequence_exceeds_declared_padding"):
            replace(manifest, padding=3)
        clip = Handoff(rev("plates"), HandoffRole.PLATE, CaptureFormat(Container.IMAGE_SEQUENCE, PLATES.video, None),
                       sequence=manifest)
        self.assertEqual(check_handoff(clip, PLATES).status, "matches_declared_metadata")
        self.assertEqual(clip.declared_frames, 3)
        tiff = replace(clip, sequence=replace(manifest, image=ImageType.TIFF))
        self.assertEqual(check_handoff(tiff, PLATES).differences[0].field, "image_sequence.type")
        self.assertEqual(check_handoff(replace(clip, sequence=missing), PLATES).status, "insufficient_metadata")
        wrong = replace(clip, format=replace(clip.format, video=replace(PLATES.video, alpha=Alpha.PREMULTIPLIED)))
        self.assertEqual(check_handoff(wrong, PLATES).differences[0].field, "video.alpha")

    def test_active_payload_and_whole_file_estimates_keep_units_separate(self):
        self.assertEqual(active_picture_rate(VIDEO).value, 995_328_000)
        self.assertEqual(active_picture_rate(replace(VIDEO, alpha=Alpha.STRAIGHT)).value, 1_492_992_000)
        self.assertEqual(packed_pcm_rate(PCM).value, 2_304_000)
        with self.assertRaisesRegex(ValueError, "requires_known_alpha"):
            active_picture_rate(replace(VIDEO, alpha=None))
        with self.assertRaisesRegex(ValueError, "known_constant_video"):
            active_picture_rate(replace(VIDEO, cadence=Cadence.VARIABLE))
        with self.assertRaisesRegex(ValueError, "even"):
            replace(VIDEO, raster=Raster(1919, 1080, Fraction(1)))
        muxed = Bitrate(Fraction(7), Fraction(10), RateBasis.ASSUMED, RateScope.WHOLE_FILE, "synthetic small-file average")
        entry = TimedStream("video", muxed, Fraction(2))
        storage = storage_plan((entry,), mux_overhead_fraction=Fraction(0), fixed_bytes_per_copy=0, copies=2)
        self.assertEqual((storage.bytes_per_copy, storage.bytes_total), (2, 4))
        self.assertEqual((storage.total_gb, storage.total_gib), (Fraction(4, 10**9), Fraction(4, 2**30)))
        with self.assertRaisesRegex(ValueError, "whole_file_rate_already_includes_muxed_overhead"):
            storage_plan((entry,), mux_overhead_fraction=Fraction(1, 10), fixed_bytes_per_copy=0, copies=2)
        with self.assertRaisesRegex(ValueError, "peak_bitrate_below_average"):
            replace(muxed, peak_bit_s=Fraction(6))
        observed = average_file_rate(1_500_000_000, 120, basis=RateBasis.MEASURED, reference="synthetic file byte count")
        self.assertEqual((observed.average_bit_s, observed.peak_bit_s, observed.scope),
                         (100_000_000, None, RateScope.WHOLE_FILE))
        with self.assertRaisesRegex(ValueError, "positive_quantity_required"):
            average_file_rate(100, 0, basis=RateBasis.DECLARED, reference="missing duration")

    def test_playback_does_not_infer_cause_or_compare_unmatched_windows(self):
        demand = Bitrate(Fraction(100), Fraction(200), RateBasis.ASSUMED, RateScope.WHOLE_FILE, "synthetic demand",
                         Fraction(1, 100))
        unknown = PlaybackObservation(30, 3, None, None, None, None, "synthetic observation")
        reported = playback_estimate(unknown, demand, 30)
        self.assertEqual(reported.status, "degraded_observation")
        self.assertEqual(reported.dropped_fraction, Fraction(1, 10))
        self.assertIsNone(reported.read_margin_bit_s)
        known = replace(unknown, dropped_frames=0, sustained_read_bit_s=Fraction(100), burst_read_bit_s=Fraction(220),
                        read_burst_window_s=Fraction(1), decode_p95_s=Fraction(1, 100))
        comparison = playback_estimate(known, demand, 30)
        self.assertEqual(comparison.status, "insufficient_playback_measurements")
        self.assertIsNone(comparison.burst_margin_bit_s)
        self.assertEqual(playback_estimate(replace(known, read_burst_window_s=Fraction(1, 100)), demand, 30)
                         .burst_margin_bit_s, 20)

    def test_craft_calculators_and_intent_are_explicit(self):
        geometry = lens_framing(LENS, 5)
        self.assertAlmostEqual(geometry.horizontal_deg, 39.5977527)
        self.assertEqual(geometry.plane_height_m, Fraction(12, 5))
        self.assertEqual(lens_framing(replace(LENS, horizontal_squeeze=Fraction(2)), 5).plane_width_m, Fraction(36, 5))
        with self.assertRaisesRegex(ValueError, "shutter_angle"):
            shutter_seconds(361, 24)
        change = exposure_change(EXPOSURE, replace(EXPOSURE, f_number=Fraction(8), nd_stops=Fraction(1)))
        self.assertEqual((change.light_at_sensor_stops, change.iso_setting_stops), (-3., 0.))
        balance = light_balance(Illuminance(Fraction(300), "isolated key"), Illuminance(Fraction(100), "isolated fill"))
        self.assertEqual((balance.key_to_fill, balance.key_plus_fill_to_fill), (3, 4))
        broad, tight = production_briefs()[0].shots
        self.assertEqual(check_cut(broad, tight, CutIntent.CONTINUITY).status, "consistent_with_declared_plan")
        crossed = replace(tight, axis_side=AxisSide.B, screen_direction=ScreenDirection.LEFT)
        self.assertEqual(check_cut(broad, crossed, CutIntent.CONTINUITY).warnings,
                         ("crosses_declared_action_axis", "reverses_declared_screen_direction"))
        self.assertEqual(check_cut(broad, crossed, CutIntent.MONTAGE).status, "creative_choice")
        self.assertEqual(broad.approach.basis, "creative_judgment_on_written_brief")

    def test_exactly_twenty_analytic_scenarios_and_reproducible_briefs(self):
        cases = scenarios()
        self.assertEqual(len({case.id for case in cases}), 20)
        for item in cases:
            with self.subTest(case=item.id):
                self.assertEqual(item.computed, item.expected)
        self.assertEqual(evaluation(), evaluation())
        self.assertEqual(len(production_briefs()), 3)
        self.assertEqual({brief.target for brief in production_briefs()}, {delivery.reference for delivery in TARGETS})
        self.assertEqual({value.topic for value in PRACTICES}, set(Topic))


class SourceReviewTests(unittest.TestCase):
    def test_exact_primary_review_source_access_edition_and_revocation(self):
        on = date(2026, 8, 1)
        camera = Specification(SpecificationKind.CAMERA, "Fictional Camera", "Firmware-r1", "fixture-camera C1 24 fps",
                               "recording mode", "The fictional camera fixture has a 24 fps mode.", on, date(2027, 1, 1))
        standard = replace(camera, kind=SpecificationKind.STANDARD, subject="Fictional Delivery", version="Edition-r1",
                           configuration="fixture container and 24 fps", statement="The fictional target specifies 24 fps.")
        software = replace(camera, kind=SpecificationKind.SOFTWARE, subject="Fictional Player", version="Player-r1",
                           configuration="x86 fixture renderer", statement="The fictional player exposes image-sequence input.")

        reviewer = "synthetic-human-reviewer"
        with tempfile.TemporaryDirectory() as directory, DecisionJournal(
            Path(directory) / "decisions", reviewers={reviewer: frozenset({ReviewerRole.EVIDENCE})},
            clock=lambda: datetime(2026, 8, 1, tzinfo=timezone.utc),
        ) as journal:
            permitted = set()

            def assess(spec, evaluation_date=on):
                return reviewed_specification(spec, on=evaluation_date, journal=journal,
                                              can_view_source=permitted.__contains__)

            def register(spec, number, source_kind, *, wrong_scope=False):
                claim = spec.claim()
                key = RevisionKey("synthetic-film-docs", f"manual-{number}", "r1")
                scope = "nearby-device" if wrong_scope else spec.source_scope
                journal.add_source(SourceRevision(key, f"urn:synthetic:manual-{number}", source_kind, "Fictional Publisher",
                                                  "a" * 64, "en", product_version=scope), reviewer=reviewer)
                journal.add_claim(claim, reviewer=reviewer)
                passage = "Synthetic specification for private-journal linkage."
                location = Locator(LocatorKind.PAGE, "fictional mode table", 0, len(passage), 5)
                evidence = EvidenceRecord(EvidenceKey(key, "fixture", "fixture", "r1", 1, "mode"), location, passage)
                eid = journal.add_evidence(evidence, reviewer=reviewer)
                journal.add_review(Review(f"review-{number}", claim.key, eid, Finding.SUPPORTS, Confidence.HIGH,
                                          "Synthetic scope check"), reviewer=reviewer)
                return key

            self.assertEqual(assess(camera).reason, "claim_mismatch")
            with self.assertRaisesRegex(ValueError, "product_version_mismatch"):
                register(camera, 1, SourceKind.MANUFACTURER, wrong_scope=True)
            correct = register(camera, 2, SourceKind.MANUFACTURER)
            self.assertEqual(assess(camera).reason, "source_view_permission_required")
            permitted.add(correct)
            verified = assess(camera)
            self.assertEqual(verified.statement, camera.statement)
            self.assertEqual(verified.citations[0].locator.page, 5)
            self.assertEqual(assess(replace(camera, statement="Modified fixture removal.")).reason, "claim_mismatch")
            self.assertEqual(assess(replace(camera, configuration="fixture camera C2")).reason, "claim_mismatch")
            self.assertEqual(assess(replace(camera, version="Firmware-r2")).status, "unknown")
            self.assertEqual(assess(camera, date(2027, 1, 1)).reason, "review_window_unavailable")
            secondary = register(standard, 3, SourceKind.MANUFACTURER)
            permitted.add(secondary)
            self.assertEqual(assess(standard).reason, "exact_primary_source_required")
            primary = register(standard, 4, SourceKind.STANDARD)
            permitted.add(primary)
            self.assertEqual(assess(standard).citations[0].authority, SourceKind.STANDARD)
            notes = register(software, 5, SourceKind.OFFICIAL_DOCUMENTATION)
            permitted.add(notes)
            self.assertEqual(assess(software).status, "reviewed_documentation")
            journal.withdraw_source(correct, reviewer=reviewer, reason="Synthetic source withdrawal")
            self.assertEqual(assess(camera).reason, "source_withdrawn")
            self.assertIsNone(assess(camera).statement)
