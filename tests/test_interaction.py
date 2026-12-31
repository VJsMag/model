"""Deterministic simulator, design taxonomy and synthetic privacy checks for #44."""

from dataclasses import replace
from fractions import Fraction
import unittest

from vjsmag.interaction import (
    Cadence, Curve, Feature, Filter, InputLink, MidiControl, Mix, Modality, OscControl, Parameter, ParameterDomain,
    Pipeline, Render, Unit,
)
from vjsmag.interaction_fixtures import DESIGN, bind, controls, environment, evaluation, movement, permission, samples, sensor
from vjsmag.interaction_sim import ChannelStatus, Cue, DeviceEvent, SyntheticSample, SyntheticTrace, simulate
from vjsmag.interaction_taxonomy import PATTERNS, TECHNIQUES
from vjsmag.signal_types import Protocol


def single(source, *, render=None):
    target = Parameter("target", .1, Mix.PRIORITY, .01, "Synthetic normalized target.")
    return Pipeline((source,), (target,), (bind(source, target.id),), render or Render(Fraction(20), 0, 40_000), DESIGN)


def reports_for(result, key):
    return [dict(frame.channels)[key] for frame in result.frames]


class InteractionContractsTests(unittest.TestCase):
    def test_taxonomy_separates_hardware_features_and_interfaces(self):
        self.assertEqual({item.modality for item in TECHNIQUES}, set(Modality))
        self.assertGreaterEqual(len(PATTERNS), 4)
        lidar = sensor("range", Modality.LIDAR, Feature.RANGE, Unit.METRE, 6.)
        infrared = sensor("infrared", Modality.INFRARED, Feature.INFRARED_LEVEL, Unit.NORMALIZED, 1.)
        tracked = sensor("motion", Modality.MOTION_TRACKING, Feature.MOTION, Unit.METRE_PER_SECOND, 3.)
        for source in (lidar, infrared, tracked):
            self.assertTrue(source.requires_opt_in)
            self.assertAlmostEqual(source.calibration.convert(25.), source.calibration.output_max / 4)
            self.assertIsNone(source.calibration.convert(101.))
        with self.assertRaisesRegex(ValueError, "sensor_feature_or_calibration_unit_mismatch"):
            replace(lidar, feature=Feature.FLOW)
        with self.assertRaisesRegex(ValueError, "control_interface_requires_controller_feature"):
            replace(lidar, link=InputLink(OscControl("/fixture/range")))
        self.assertIs(InputLink(MidiControl(1, 21)).protocol, Protocol.MIDI)
        self.assertIs(InputLink(OscControl("/fixture/gain")).protocol, Protocol.OSC)
        with self.assertRaisesRegex(ValueError, "literal_osc_address_required"):
            OscControl("udp://127.0.0.1:8000/sensor")
        with self.assertRaisesRegex(ValueError, "literal_osc_address_required"):
            OscControl("/sensor/*")
        with self.assertRaisesRegex(ValueError, "calibration_revision_mismatch"):
            replace(lidar, revision=replace(lidar.revision, revision="r2"))
        self.assertNotEqual(lidar.calibration.revision, lidar.revision)

    def test_mapping_units_curve_and_cadence(self):
        source = environment()[0].pipeline.sensors[0]
        pipeline = single(source)
        mapping = pipeline.mappings[0]
        self.assertEqual(mapping.map(-100.), 0.)
        self.assertEqual(mapping.map(1000.), 1.)
        self.assertAlmostEqual(replace(mapping, curve=Curve.SMOOTHSTEP).map(250.), .15625)
        self.assertAlmostEqual(replace(mapping, curve=Curve.INVERTED).map(250.), .75)
        with self.assertRaisesRegex(ValueError, "mapping_requires_compatible_calibrated_source"):
            replace(pipeline, mappings=(replace(mapping, unit=Unit.METRE),))
        with self.assertRaisesRegex(ValueError, "duplicate_sensor_parameter_or_mapping"):
            replace(pipeline, mappings=(mapping, mapping))
        with self.assertRaisesRegex(ValueError, "nominal_sample_rate_out_of_range"):
            Cadence(Fraction(1001))

    def test_finite_samples_only_and_deterministic_duplicate_handling(self):
        channel = movement()[0].pipeline.sensors[0]
        observed = samples(channel, (30., 50.))
        with self.assertRaisesRegex(ValueError, "bounded_finite_scalar_required"):
            replace(observed[0], raw=float("nan"))
        with self.assertRaisesRegex(ValueError, "arrival_precedes_capture"):
            replace(observed[1], arrival_us=0)
        with self.assertRaisesRegex(ValueError, "conflicting_synthetic_sample_payload"):
            SyntheticTrace(100_000, frozenset({channel.id}), (observed[0], replace(observed[0], raw=42.)))
        with self.assertRaisesRegex(ValueError, "ambiguous_device_events"):
            SyntheticTrace(100_000, frozenset(), (),
                           (DeviceEvent(channel.id, 0, True), DeviceEvent(channel.id, 0, False)))


class SimulatorTests(unittest.TestCase):
    def test_noise_and_step_delay_are_distinct(self):
        result = evaluation()
        noise = result["noise_trial"]
        self.assertAlmostEqual(noise["rms_unfiltered"], .08633970960)
        self.assertAlmostEqual(noise["rms_filtered"], .00204123278)
        self.assertEqual(result["step_trial"]["unfiltered_90_percent_us"], 58_000)
        self.assertEqual(result["step_trial"]["filtered_90_percent_us"], 258_000)
        report = environment()[1].run()
        light, room = report.sensors
        self.assertEqual((light.nominal_hz, room.nominal_hz), (20, 20))
        self.assertEqual(light.max_period_deviation_us, 0)

    def test_unstable_tracking_gap_and_reacquisition(self):
        case = movement()[1]
        result = case.run()
        depth = reports_for(result, "depth")
        self.assertEqual(depth[1:8], [ChannelStatus.REACQUIRING, ChannelStatus.AVAILABLE, ChannelStatus.UNSTABLE,
                                     ChannelStatus.REACQUIRING, ChannelStatus.REACQUIRING,
                                     ChannelStatus.REACQUIRING, ChannelStatus.AVAILABLE])
        metrics = result.sensors[0]
        self.assertEqual((metrics.unstable_samples, metrics.observed_sequence_gaps), (1, 1))
        self.assertEqual(result.frames[3].parameters[0].value, .15)
        self.assertIs(result.frames[3].parameters[1].domain, ParameterDomain.SOUND)
        self.assertEqual(result.frames[3].feedback.cue, Cue.DEGRADED)
        self.assertEqual(result.frames[3].feedback.text, DESIGN.nonparticipation_option)

    def test_late_out_of_order_gap_and_out_of_range(self):
        source = sensor("light", Modality.ENVIRONMENT, Feature.ILLUMINANCE, Unit.LUX, 100.,
                        Filter(freshness_us=90_000))
        stream = tuple(SyntheticSample(source.id, source.revision, seq, capture, arrival, raw, 1.)
                       for seq, capture, arrival, raw in (
                           (0, 0, 0, 10.), (1, 30_000, 75_000, 20.), (2, 55_000, 55_000, 30.),
                           (3, 110_000, 200_000, 30.), (4, 205_000, 205_000, 110.), (5, 245_000, 245_000, 45.),
                       ))
        trace = SyntheticTrace(300_000, frozenset({"light"}), stream)
        result = simulate(single(source, render=Render(Fraction(100), 0, 40_000)), trace)
        self.assertEqual(result, simulate(single(source, render=Render(Fraction(100), 0, 40_000)),
                                          replace(trace, samples=tuple(reversed(stream)))))
        metric = result.sensors[0]
        self.assertEqual((metric.observed_sequence_gaps, metric.reordered_samples, metric.too_late_samples,
                          metric.outside_calibration), (1, 1, 1, 1))
        self.assertEqual(metric.max_period_deviation_us, 45_000)
        self.assertIn(ChannelStatus.OUT_OF_CALIBRATION, reports_for(result, "light"))

    def test_missing_device_and_reconnect_resets_smoothing(self):
        missing = movement()[2].run()
        self.assertEqual(set(reports_for(missing, "depth")), {ChannelStatus.MISSING_DEVICE})
        self.assertEqual(missing.sensors[0].admitted_samples, 0)
        source = sensor("light", Modality.ENVIRONMENT, Feature.ILLUMINANCE, Unit.LUX, 100.,
                        Filter(alpha=.25, freshness_us=120_000))
        data = samples(source, (80., 99., 10.))
        trace = SyntheticTrace(160_000, frozenset({"light"}), (data[0], replace(data[1], arrival_us=88_000), data[2]),
                               (DeviceEvent("light", 45_000, False), DeviceEvent("light", 80_000, True)))
        result = simulate(single(source), trace)
        self.assertEqual(reports_for(result, "light")[:3], [ChannelStatus.AVAILABLE, ChannelStatus.MISSING_DEVICE,
                                                            ChannelStatus.AVAILABLE])
        self.assertAlmostEqual(result.frames[2].parameters[0].value, .1)
        self.assertEqual(result.sensors[0].admitted_samples, 2)

    def test_expired_signal_does_not_blend_into_a_new_arrival(self):
        source = sensor("light", Modality.ENVIRONMENT, Feature.ILLUMINANCE, Unit.LUX, 100.,
                        Filter(alpha=.25, freshness_us=100_000))
        first, later = samples(source, (80., 15.))
        later = replace(later, arrival_us=110_000)
        trace = SyntheticTrace(170_000, frozenset({"light"}), (first, later))
        result = simulate(single(source), trace)
        self.assertIs(reports_for(result, "light")[2], ChannelStatus.STALE)
        # The next latch is also exactly at the newer sample's capture expiry.
        self.assertIs(reports_for(result, "light")[3], ChannelStatus.STALE)
        faster = simulate(single(source, render=Render(Fraction(100), 0, 40_000)), trace)
        self.assertAlmostEqual(faster.frames[11].parameters[0].value, .15)

    def test_exact_timeline_latency_and_dropped_render_frames(self):
        source = sensor("light", Modality.ENVIRONMENT, Feature.ILLUMINANCE, Unit.LUX, 100.,
                        Filter(processing_us=3_000, freshness_us=120_000))
        pipeline = single(source, render=Render(Fraction(20), 8_000, 60_000))
        seen = SyntheticSample(source.id, source.revision, 0, 12_000, 19_000, 65., 1.)
        trace = SyntheticTrace(160_000, frozenset({"light"}), (seen,))
        ordinary = simulate(pipeline, trace)
        stages = ordinary.contributions[0]
        self.assertEqual((stages.acquisition_to_arrival_us, stages.filter_processing_us, stages.wait_for_render_us,
                          stages.presentation_delay_us, stages.total_us), (7000, 3000, 28_000, 8000, 46_000))
        dropped = simulate(pipeline, replace(trace, dropped_frames=frozenset({1})))
        self.assertEqual([frame.number for frame in dropped.frames], [0, 2, 3])
        self.assertEqual(dropped.latency.over_target, 1)
        self.assertEqual(dropped.latency.p95_us, 96_000)
        self.assertEqual(dropped.latency.observations, 1)
        self.assertIs(reports_for(dropped, "light")[-1], ChannelStatus.STALE)
        unsupported = Render(Fraction(60_000, 1001), 0, 50_000)
        fractional = simulate(replace(pipeline, render=unsupported), trace)
        self.assertEqual(fractional.frames[1].presentation_us, Fraction(50_050, 3))
        with self.assertRaisesRegex(ValueError, "render_frame_limit_or_unknown_drop"):
            simulate(pipeline, replace(trace, dropped_frames=frozenset({99})))

    def test_arbitration_fallback_priority_mean_and_ties(self):
        conflict, priority, _ = controls()
        self.assertEqual(conflict.run().frames[0].feedback.cue, Cue.SHARED_CONTROL)
        self.assertEqual(conflict.run().frames[0].parameters[0].response, "conflict_fallback")
        self.assertAlmostEqual(conflict.run().frames[0].parameters[0].value, .3)
        self.assertAlmostEqual(priority.run().frames[0].parameters[0].value, .1)
        self.assertEqual(conflict.run().frames[1].parameters[0].response, "mapped_sample")
        equal = replace(priority.pipeline, mappings=tuple(replace(mapping, priority=1)
                                                          for mapping in priority.pipeline.mappings))
        self.assertEqual(simulate(equal, priority.trace, consent=priority.consent).frames[0]
                         .parameters[0].response, "conflict_fallback")
        focus, texture = priority.pipeline.parameters
        mean = replace(priority.pipeline, parameters=(replace(focus, mix=Mix.MEAN), texture))
        self.assertAlmostEqual(simulate(mean, priority.trace, consent=priority.consent).frames[0].parameters[0].value, .5)


class OptInTests(unittest.TestCase):
    def setUp(self):
        self.source = sensor("depth", Modality.DEPTH_CAMERA, Feature.RANGE, Unit.METRE, 4.,
                             Filter(freshness_us=150_000, alpha=.25))
        self.pipeline = single(self.source, render=Render(Fraction(20), 8_000, 60_000))
        self.trace = SyntheticTrace(170_000, frozenset({"depth"}), samples(self.source, (80., 90., 20., 10.)))
        self.grant = permission(self.source, 170_000)

    def test_fail_closed_missing_wrong_purpose_and_wrong_revision(self):
        for consent in ((), (replace(self.grant, purpose="unrelated"),),
                        (replace(self.grant, revision=replace(self.grant.revision, revision="stale")),)):
            with self.subTest(consent=consent):
                report = simulate(self.pipeline, self.trace, consent=consent)
                self.assertEqual(set(reports_for(report, "depth")), {ChannelStatus.OPT_IN_REQUIRED})
                self.assertEqual(report.sensors[0].admitted_samples, 0)
                self.assertIsNone(report.latency.p95_us)
                self.assertTrue(all(x.parameters[0].response == "fallback" for x in report.frames))
                self.assertEqual(report.frames[0].feedback.alternative, DESIGN.nonparticipation_option)

    def test_revoke_after_latch_and_before_presentation_then_regrant(self):
        revoked = replace(self.grant, revoked_us=54_000)
        later = replace(self.grant, starts_us=90_000)
        result = simulate(self.pipeline, self.trace, consent=(revoked, later))
        self.assertEqual(reports_for(result, "depth")[:3], [ChannelStatus.AVAILABLE, ChannelStatus.OPT_IN_REQUIRED,
                                                             ChannelStatus.AVAILABLE])
        self.assertAlmostEqual(result.frames[2].parameters[0].value, .2)
        self.assertEqual(result.frames[1].parameters[0].response, "fallback")
        self.assertEqual(result.latency.observations, 3)
        with self.assertRaisesRegex(ValueError, "overlapping_exact_opt_in_windows"):
            simulate(self.pipeline, self.trace, consent=(self.grant, later))

    def test_samples_captured_before_opt_in_or_with_stale_revision_stay_excluded(self):
        first, second, third, fourth = self.trace.samples
        late = replace(first, arrival_us=70_000)
        bad_revision = replace(third, revision=replace(third.revision, revision="stale"))
        trace = replace(self.trace, samples=(late, second, bad_revision, fourth))
        late_opt_in = replace(self.grant, starts_us=60_000)
        result = simulate(self.pipeline, trace, consent=(late_opt_in,))
        self.assertEqual(reports_for(result, "depth"), [ChannelStatus.OPT_IN_REQUIRED, ChannelStatus.OPT_IN_REQUIRED,
                                                         ChannelStatus.NO_SAMPLE, ChannelStatus.AVAILABLE])
        self.assertEqual(result.sensors[0].admitted_samples, 1)
        self.assertEqual(result.sensors[0].wrong_revision_samples, 1)
        self.assertAlmostEqual(result.frames[-1].parameters[0].value, .1)

    def test_expiry_at_exact_presentation_time(self):
        consent = replace(self.grant, expires_us=58_000)
        result = simulate(self.pipeline, self.trace, consent=(consent,))
        self.assertIs(reports_for(result, "depth")[1], ChannelStatus.OPT_IN_REQUIRED)
        self.assertEqual(result.latency.observations, 1)
