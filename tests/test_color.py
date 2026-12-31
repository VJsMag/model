"""Independent numeric probes and provenance gates for synthetic color workflows."""

from dataclasses import replace
from datetime import date, datetime, timezone
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from vjsmag.color_display import assess_display, delta_e76
from vjsmag.color_fixtures import (
    DISPLAY_PQ, DISPLAY_SRGB, FORMAT_709, FORMAT_PQ, MASTERING, ON, SCENE_709, display_fixture, display_report,
    example_table, led_workflow, numeric_report, projector_workflow, workflows,
)
from vjsmag.color_image import (
    DurationRounding, Extent, FilterDomain, LutKind, LutTable, Plane, Resample, plan_cadence, scale_plane,
    scale_rgb, subsample_chroma,
)
from vjsmag.color_math import (
    Adaptation, GamutPolicy, RGBEncoding, Referent, RenderIntent, Rendering, Scale, Space, Transfer, apply,
    convert_linear, convert_rgb, decode_transfer, dot, encode_transfer, gamut_map, rgb_to_xyz_matrix,
)
from vjsmag.color_pipeline import Basis, Picture, audit_workflow
from vjsmag.color_signal import (
    Components, DigitalRange, Excursions, SignalTags, Siting, audit_metadata, pack_codes, rgb_to_ycbcr, unpack_codes,
    ycbcr_to_rgb,
)
from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, Review, SourceKind, SourceRevision,
)
from vjsmag.signal_budget import Sampling


class ColorMathTests(unittest.TestCase):
    def assertTripleClose(self, actual, expected, tolerance=1e-9):
        for value, reference in zip(actual, expected, strict=True):
            self.assertAlmostEqual(value, reference, delta=tolerance)

    def test_primary_matrix_and_white_adaptation(self):
        # Published normalized BT.709 XYZ matrix values, independent of the xy construction.
        self.assertTripleClose(apply(rgb_to_xyz_matrix(Space.BT709), (1., 0., 0.)),
                               (.4123907993, .2126390059, .0193308187))
        self.assertTripleClose(apply(rgb_to_xyz_matrix(Space.BT2020), (1., 1., 1.)),
                               (.9504559271, 1., 1.0890577508))
        adapted = convert_linear((1., 1., 1.), Space.BT709, Space.AP0, adaptation=Adaptation.BRADFORD)
        self.assertTripleClose(adapted, (1., 1., 1.))
        no_adaptation = convert_linear((1., 1., 1.), Space.BT709, Space.AP1, adaptation=Adaptation.NONE)
        self.assertGreater(abs(no_adaptation[2] - 1), .05)
        value = (.31, .12, .74)
        mapped = convert_linear(value, Space.AP1, Space.P3D65, adaptation=Adaptation.BRADFORD)
        self.assertTripleClose(convert_linear(mapped, Space.P3D65, Space.AP1, adaptation=Adaptation.BRADFORD), value)

    def test_transfer_curves_have_explicit_units_and_reference(self):
        self.assertAlmostEqual(decode_transfer(.5, Transfer.SRGB), .2140411405)
        self.assertAlmostEqual(decode_transfer(.5, Transfer.GAMMA24), .1894645708)
        self.assertAlmostEqual(encode_transfer(.18, Transfer.BT709_OETF), .4090077289)
        self.assertAlmostEqual(encode_transfer(100., Transfer.PQ), .5080784215)
        self.assertAlmostEqual(encode_transfer(0., Transfer.PQ), 7.309559e-7, delta=1e-12)
        self.assertEqual(decode_transfer(0., Transfer.PQ), 0.)
        self.assertAlmostEqual(decode_transfer(.75, Transfer.PQ), 983.3778556, places=5)
        self.assertAlmostEqual(decode_transfer(.5, Transfer.HLG_OETF), 1 / 12)
        for transfer in (Transfer.SRGB, Transfer.GAMMA22, Transfer.GAMMA24, Transfer.BT709_OETF, Transfer.HLG_OETF):
            for value in (0., .001, .1, .6, .9, 1.):
                self.assertAlmostEqual(decode_transfer(encode_transfer(value, transfer), transfer), value, delta=1e-7)
        with self.assertRaisesRegex(ValueError, "pq_requires_display"):
            RGBEncoding(Space.BT2020, Transfer.PQ, Referent.SCENE, Scale.RELATIVE)
        with self.assertRaisesRegex(ValueError, "oetf_requires_scene"):
            RGBEncoding(Space.BT2020, Transfer.HLG_OETF, Referent.DISPLAY, Scale.RELATIVE)
        with self.assertRaisesRegex(ValueError, "outside_reference_domain"):
            encode_transfer(10_001, Transfer.PQ)

    def test_gamut_policy_and_reference_domain_boundaries(self):
        wide = convert_linear((1., 0., 0.), Space.BT2020, Space.BT709, adaptation=Adaptation.NONE)
        self.assertGreater(wide[0], 1.65)
        self.assertLess(wide[1], -.12)
        self.assertEqual(gamut_map(wide, Space.BT709, GamutPolicy.PRESERVE, ceiling=1.).outside, (0, 1, 2))
        with self.assertRaisesRegex(ValueError, "outside_destination_cube"):
            gamut_map(wide, Space.BT709, GamutPolicy.REJECT, ceiling=1.)
        self.assertEqual(gamut_map(wide, Space.BT709, GamutPolicy.CLIP, ceiling=1.).values, (1., 0., 0.))
        compressed = gamut_map(wide, Space.BT709, GamutPolicy.COMPRESS, ceiling=1.).values
        weights = rgb_to_xyz_matrix(Space.BT709)[1]
        self.assertAlmostEqual(dot(weights, wide), dot(weights, compressed))
        self.assertTrue(all(0 <= channel <= 1 for channel in compressed))
        with self.assertRaisesRegex(ValueError, "explicit_rendering"):
            convert_rgb((.18, .18, .18), SCENE_709, DISPLAY_SRGB, adaptation=Adaptation.NONE,
                        gamut=GamutPolicy.CLIP, ceiling=1.)
        pq = encode_transfer(100., Transfer.PQ)
        sdr = convert_rgb((pq, pq, pq), DISPLAY_PQ, DISPLAY_SRGB, adaptation=Adaptation.NONE,
                          gamut=GamutPolicy.REJECT, ceiling=1., rendering=RenderIntent(Rendering.REINHARD, 100.))
        self.assertAlmostEqual(decode_transfer(sdr.encoded[0], Transfer.SRGB), .5)


class SignalAndImageTests(unittest.TestCase):
    def test_digital_range_code_round_trip_and_genuine_clamping(self):
        for digital in DigitalRange:
            encoding = replace(FORMAT_709, digital_range=digital)
            for code in range(256):
                un = unpack_codes((code, code, code), encoding, policy=Excursions.PRESERVE)
                encoded = pack_codes(un.values, encoding, policy=Excursions.PRESERVE)
                self.assertEqual(encoded.codes, (code, code, code))
                self.assertEqual(encoded.quantization_error, (0, 0, 0))
        signal = replace(FORMAT_709, digital_range=DigitalRange.LIMITED, bit_depth=10)
        values = unpack_codes((64, 502, 940), signal, policy=Excursions.REJECT)
        self.assertEqual(values.values, (0, Fraction(1, 2), 1))
        with self.assertRaisesRegex(ValueError, "outside_nominal"):
            unpack_codes((63, 64, 941), signal, policy=Excursions.REJECT)
        clipped = unpack_codes((63, 64, 941), signal, policy=Excursions.CLIP)
        self.assertEqual((clipped.values, clipped.clipped), ((0, 0, 1), (0, 2)))
        limited_as_full = unpack_codes((64, 64, 940), replace(signal, digital_range=DigitalRange.FULL),
                                       policy=Excursions.REJECT)
        self.assertEqual(limited_as_full.values, (Fraction(64, 1023), Fraction(64, 1023), Fraction(940, 1023)))

    def test_matrix_order_and_chroma_quantization(self):
        for matrix, red_luma in ((Components.BT709, .2126), (Components.BT2020, .2627)):
            sample = rgb_to_ycbcr((1., 0., 0.), matrix)
            self.assertAlmostEqual(sample[0], red_luma)
            self.assertAlmostEqual(sample[2], .5)
            for value, expected in zip(ycbcr_to_rgb(sample, matrix), (1., 0., 0.), strict=True):
                self.assertAlmostEqual(value, expected)
        black = unpack_codes((64, 512, 512), FORMAT_PQ, policy=Excursions.REJECT)
        self.assertEqual(black.values, (0, 0, 0))
        high = unpack_codes((940, 960, 64), FORMAT_PQ, policy=Excursions.REJECT)
        self.assertEqual(high.values, (1, Fraction(1, 2), -Fraction(1, 2)))
        self.assertEqual(pack_codes((.5, .5, .5), FORMAT_709, policy=Excursions.REJECT).quantization_error[0], Fraction(1, 510))
        self.assertEqual(pack_codes((.5, .5, .5), replace(FORMAT_709, bit_depth=10),
                                    policy=Excursions.REJECT).quantization_error[0], Fraction(1, 2046))

    def test_linear_scaling_and_centered_chroma_reconstruction(self):
        edge = Plane(Extent(2, 1), (0., 1.))
        self.assertEqual(scale_plane(edge, Extent(4, 1), Resample.BILINEAR).values, (0., .25, .75, 1.))
        plate = (edge, edge, edge)
        linear = scale_rgb(plate, DISPLAY_SRGB, Extent(1, 1), filter=Resample.BOX, domain=FilterDomain.LINEAR)
        coded = scale_rgb(plate, DISPLAY_SRGB, Extent(1, 1), filter=Resample.BOX, domain=FilterDomain.CODE)
        self.assertAlmostEqual(linear[0].values[0], .7353569831)
        self.assertEqual(coded[0].values[0], .5)
        ramp = Plane(Extent(4, 2), (.1, .1, .3, .3) * 2)
        y = Plane(Extent(4, 2), (.6,) * 8)
        sampled = subsample_chroma(y, ramp, ramp, sampling=Sampling.YUV_420, siting=Siting.CENTER)
        self.assertEqual(sampled.cb.extent, Extent(2, 1))
        self.assertEqual(sampled.reconstruct()[0], y)
        for value, expected in zip(sampled.reconstruct()[1].values, (.1, .15, .25, .3) * 2, strict=True):
            self.assertAlmostEqual(value, expected)
        with self.assertRaisesRegex(ValueError, "centered"):
            subsample_chroma(y, ramp, ramp, sampling=Sampling.YUV_422, siting=Siting.LEFT)
        with self.assertRaisesRegex(ValueError, "downsample"):
            scale_plane(edge, Extent(4, 1), Resample.BOX)

    def test_lut_interpolation_domain_and_cadence(self):
        table = LutTable(LutKind.THREE_D, 2, (0., 0., 0.), (1., 1., 1.),
                         tuple((float(b), float(r), float(g)) for b in range(2) for g in range(2) for r in range(2)),
                         DISPLAY_SRGB, DISPLAY_SRGB)
        res = table.apply((.2, .7, .4), expected_digest=table.digest, clamp_domain=False)
        self.assertEqual(res, (.4, .2, .7))
        with self.assertRaisesRegex(ValueError, "outside_domain"):
            table.apply((1.1, 0., 0.), expected_digest=table.digest, clamp_domain=False)
        self.assertEqual(table.apply((1.1, 0., 0.), expected_digest=table.digest, clamp_domain=True), (0., 1., 0.))
        with self.assertRaisesRegex(ValueError, "digest_mismatch"):
            table.apply((0., 0., 0.), expected_digest="0" * 64, clamp_domain=False)
        repeated = plan_cadence(4, 24, 48, rounding=DurationRounding.EXACT)
        self.assertEqual(repeated.source_indices, (0, 0, 1, 1, 2, 2, 3, 3))
        self.assertEqual((repeated.repeated_source_uses, repeated.duration_delta_s), (4, 0))
        dropped = plan_cadence(4, 48, 24, rounding=DurationRounding.EXACT)
        self.assertEqual((dropped.source_indices, dropped.dropped_source_frames), ((1, 3), 2))
        with self.assertRaisesRegex(ValueError, "fractional_frame"):
            plan_cadence(3, 24, 30, rounding=DurationRounding.EXACT)
        self.assertEqual(plan_cadence(3, 24, 30, rounding=DurationRounding.COVER).duration_delta_s, Fraction(1, 120))


class WorkflowAndDisplayTests(unittest.TestCase):
    def test_metadata_loss_range_and_mastering_fields_and_lut_pin(self):
        before = SignalTags.from_encoding(FORMAT_PQ, MASTERING)
        after = replace(before, digital_range=None, transfer=None, hdr=replace(MASTERING, max_cll_cd_m2=None))
        audit = audit_metadata(before, after)
        self.assertEqual(audit.lost, ("transfer", "digital_range", "hdr.max_cll_cd_m2"))
        self.assertEqual(audit.destination_missing, ("transfer", "digital_range"))
        with self.assertRaisesRegex(ValueError, "incomplete_color_metadata"):
            after.resolve()
        plan = led_workflow()
        first, ingest = plan.stages
        missing = replace(ingest.destination, tags=replace(ingest.destination.tags, digital_range=None, hdr=None))
        rejected = audit_workflow(replace(plan, stages=(first, replace(ingest, destination=missing))))
        self.assertEqual(rejected.status, "requires_review")
        self.assertTrue({"tag_lost", "destination_unknown"} <= {item.code for item in rejected.findings})
        different = replace(ingest.source, picture=Picture(1920, 1080, 60, 1))
        finding = audit_workflow(replace(plan, stages=(first, replace(ingest, source=different))))
        self.assertIn("upstream_picture_discontinuity", {item.code for item in finding.findings})
        pin = next(stage.lut for stage in projector_workflow().stages if stage.lut is not None)
        pin.verify_table(example_table())
        with self.assertRaisesRegex(ValueError, "does_not_match_exact_pin"):
            pin.verify_table(replace(example_table(), domain_max=(2., 2., 2.)))

    def test_schema_reference_mode_outputs_and_rationals(self):
        path = Path(__file__).parents[1] / "contracts"
        wf = json.loads((path / "color-workflow.schema.json").read_text())
        ds = json.loads((path / "color-display.schema.json").read_text())
        registry = Registry().with_resource(wf["$id"], Resource.from_contents(wf))
        command_reports = ((wf, workflows()), (ds, display_report()))
        for schema, report in command_reports:
            with self.subTest(schema=schema["$id"]):
                Draft202012Validator.check_schema(schema)
                validator = Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())
                instance = json.loads(json.dumps(report, default=date.isoformat))
                validator.validate(instance)
                instance["calibrated"] = True
                self.assertFalse(validator.is_valid(instance))
        self.assertEqual(numeric_report()["passed"], numeric_report()["total"])
        self.assertEqual(numeric_report(), numeric_report())
        self.assertTrue(all(value["status"] == "declared_plan_consistent" for value in workflows()["reviews"]))
        self.assertEqual(Picture(1920, 1080, 120_000, 2002), Picture(1920, 1080, 60_000, 1001))

    def test_display_notes_and_synthetic_patches_cannot_claim_measured(self):
        capability, fixture = display_fixture()
        document = replace(capability, source=replace(capability.source, basis=Basis.DOCUMENTATION))
        results = assess_display(document.display, on=ON, limit_delta_e76=2., input_encoding=fixture.input_encoding,
                                 capability=document)
        self.assertEqual(results.capability_status, "input_listed_in_supplied_documentation")
        self.assertEqual(results.measurement_status, "not_measured")
        self.assertIsNone(results.sampled_patches_within_limit)
        synthetic = assess_display(document.display, on=ON, limit_delta_e76=2., input_encoding=fixture.input_encoding,
                                   capability=document, measurement=fixture)
        self.assertEqual(synthetic.measurement_status, "synthetic_patch_result")
        self.assertTrue(synthetic.sampled_patches_within_limit)
        self.assertAlmostEqual(delta_e76((0., 0., 0.), (1., 1., 1.), (1., 1., 1.)), 100.)
        with self.assertRaisesRegex(ValueError, "documentation_cannot"):
            replace(fixture, source=document.source)

    def test_only_exact_authorized_review_unlocks_measured_patch_summary(self):
        cap, sample = display_fixture()
        measurement = replace(sample, source=replace(sample.source, basis=Basis.MEASUREMENT))
        claim = measurement.claim()
        review_actor = "synthetic-human-reviewer"
        with tempfile.TemporaryDirectory() as folder, DecisionJournal(
            Path(folder) / "decisions", reviewers={review_actor: frozenset({ReviewerRole.EVIDENCE})},
            clock=lambda: datetime(2026, 8, 1, tzinfo=timezone.utc),
        ) as journal:
            allowed = set()

            def assess(display, snapshot, day=ON, *, limit=2.):
                return assess_display(display, on=day, limit_delta_e76=limit, input_encoding=sample.input_encoding,
                                      capability=cap, measurement=snapshot, journal=journal,
                                      can_view_source=allowed.__contains__)

            self.assertEqual(assess(cap.display, measurement).measurement_status, "measurement_unreviewed")
            origin = measurement.source
            portrait = SourceRevision(origin.revision, origin.reference, SourceKind.REPRODUCED_TEST, "Synthetic fixture",
                                      origin.snapshot_sha256, "en", product_version=measurement.source_scope)
            journal.add_source(portrait, reviewer=review_actor)
            journal.add_claim(claim, reviewer=review_actor)
            excerpt = "Synthetic meter samples for testing the bound workflow."
            packet = EvidenceRecord(EvidenceKey(origin.revision, "fixture", "fixture", "r1", 1, "record"),
                                    Locator(LocatorKind.HEADING, origin.locator, 0, len(excerpt)), excerpt)
            evidence = journal.add_evidence(packet, reviewer=review_actor)
            journal.add_review(Review("patch-review", claim.key, evidence, Finding.SUPPORTS, Confidence.HIGH,
                                      "Synthetic link verified by the fixture"),
                               reviewer=review_actor)
            self.assertEqual(assess(cap.display, measurement).measurement_status, "measurement_source_unavailable")
            allowed.add(origin.revision)
            accepted = assess(cap.display, measurement)
            self.assertEqual(accepted.measurement_status, "reviewed_sampled_patches")
            self.assertEqual(accepted.citations[0].snapshot_sha256, origin.snapshot_sha256)
            self.assertFalse(assess(cap.display, measurement, limit=.01).sampled_patches_within_limit)
            self.assertEqual(assess(replace(cap.display, firmware="r2"), measurement).measurement_status,
                             "measurement_scope_mismatch")
            self.assertEqual(assess(cap.display, measurement, date(2027, 1, 1)).measurement_status,
                             "measurement_review_window_unavailable")
            changed = replace(measurement, observed_peak_cd_m2=105.)
            self.assertEqual(assess(cap.display, changed).measurement_status, "measurement_unreviewed")
            journal.withdraw_source(origin.revision, reviewer=review_actor, reason="Synthetic source withdrawal")
            self.assertEqual(assess(cap.display, measurement).measurement_status, "measurement_unreviewed")
