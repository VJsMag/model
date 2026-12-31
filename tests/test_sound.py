"""Independent DSP oracles, synthetic timing and offline mapping checks for #48."""

from cmath import exp as complex_exp
from dataclasses import replace
from datetime import date
from fractions import Fraction
from math import exp, pi
import unittest

from vjsmag.lineage import RevisionKey
from vjsmag.signal_budget import LatencyStage, TimingBasis
from vjsmag.sound_clock import (
    BeatGrid, GridBasis, MidiEvent, MidiKind, beat_phase, estimate_tempo, midi_clock, plan_presentations, track_tempo,
)
from vjsmag.sound_dsp import (
    Analysis, Band, EnvelopeTimes, Onset, Window, analyze_windows, band_energy, detect_onsets, envelope_follow,
    fft, power_spectrum, signal_level,
)
from vjsmag.sound_fixtures import BANDS, CLOCK, MAPPINGS, RATE, evaluation, impulses, midi_fixture, sine, tempo_fixture, tone_fixture
from vjsmag.sound_guides import RECIPES, recipe_compatibility
from vjsmag.sound_metrics import score_onsets
from vjsmag.sound_routing import (
    Buffer, InputKind, InputRoute, MonoBlock, OscControl, OscValue, PCMBlock, PathStages, assess_route,
    reaction_budget, select_channel, window_timing,
)
from vjsmag.sound_visual import Feature, FeatureInput, Mapping, Parameter, Scale, SceneGate, analyze_reactive, map_value
from vjsmag.software import Basis, Catalog, Deployment, Edition, Environment, Facet, Fact, Label, Product, Question, Release, ReleaseKey


class DspTests(unittest.TestCase):
    def test_fft_against_independent_direct_transform_and_inverse(self):
        data = (1 + 2j, -1, 2j, -.25, 4, .5j, 0, -.5j)
        expected = tuple(sum(value * complex_exp(-2j * pi * k * i / len(data)) for i, value in enumerate(data))
                         for k in range(len(data)))
        actual = fft(data)
        for actual_bin, oracle in zip(actual, expected, strict=True):
            self.assertAlmostEqual(abs(actual_bin - oracle), 0., places=11)
        for recovered, source in zip(fft(actual, inverse=True), data, strict=True):
            self.assertAlmostEqual(abs(recovered - source), 0., places=12)
        self.assertEqual(fft((1., 0., 0., 0.)), (1., 1., 1., 1.))
        with self.assertRaisesRegex(ValueError, "power_of_two"):
            fft((0., 0., 0.))
        with self.assertRaisesRegex(ValueError, "bounded_fft_coefficient"):
            fft((complex(float("nan"), 1), 0.))

    def test_spectrum_weighted_power_dc_nyquist_and_bands(self):
        data = tone_fixture()
        for window in (Window.RECTANGULAR, Window.HANN):
            with self.subTest(window=window):
                spectrum = power_spectrum(data, RATE, window)
                self.assertEqual(spectrum.bin_width_hz, Fraction(125, 16))
                self.assertEqual(spectrum.peak_hz(), 125)
                low, middle, high = band_energy(spectrum, BANDS)
                self.assertAlmostEqual(low.mean_square, .18)
                self.assertAlmostEqual(middle.mean_square, .03125)
                self.assertAlmostEqual(high.mean_square, 0.)
                self.assertAlmostEqual(sum(spectrum.bin_mean_square), .21125)
        dc = power_spectrum((.5,) * 8, 8, Window.RECTANGULAR)
        self.assertEqual(dc.bin_mean_square, (.25, 0., 0., 0., 0.))
        nyquist = power_spectrum((1., -1.) * 4, 8, Window.RECTANGULAR)
        earlier, last = band_energy(nyquist, (Band("earlier", 0, 3), Band("last", 3, 4)))
        self.assertEqual((earlier.mean_square, last.mean_square, last.bin_count), (0., 1., 2))
        with self.assertRaisesRegex(ValueError, "nyquist"):
            band_energy(nyquist, (Band("outside", 4, 5),))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            band_energy(nyquist, (Band("a", 0, 3), Band("b", 2, 4)))

    def test_envelope_attacks_releases_and_declared_levels(self):
        times = EnvelopeTimes(Fraction(1, 100), Fraction(2, 100))
        samples = (-1.,) * 10 + (0.,) * 20
        envelope = envelope_follow(samples, 1000, times)
        self.assertAlmostEqual(envelope[9], 1 - exp(-1))
        self.assertAlmostEqual(envelope[-1], (1 - exp(-1)) * exp(-1))
        self.assertEqual(envelope_follow((-1.5, 0., .4), 48000, EnvelopeTimes(0, 0)), (1.5, 0., .4))
        level = signal_level((-1.5, -.5, .5, 1.))
        self.assertEqual((level.peak, level.at_or_over_full_scale), (1.5, 2))
        self.assertAlmostEqual(level.rms**2, 3.75 / 4)
        with self.assertRaisesRegex(ValueError, "finite_bounded_audio_sample"):
            signal_level((float("inf"),))

    def test_complete_windows_and_readiness(self):
        config = Analysis(8000, 128, 64)
        frames = analyze_windows((0.,) * 255, config, BANDS)
        self.assertEqual([(x.first_sample, x.centre_sample, x.ready_after_sample) for x in frames],
                         [(0, 64, 128), (64, 128, 192)])
        self.assertIsNone(frames[0].peak_hz)
        self.assertEqual(analyze_windows((0.,) * 127, config, BANDS), ())

    def test_matching_is_one_to_one_and_undefined_cases_stay_unknown(self):
        matched = score_onsets((100, 200, 300), (99, 103, 198, 500), 1000, tolerance_s=Fraction(1, 200))
        self.assertEqual((matched.true_positives, matched.false_positives, matched.false_negatives), (2, 2, 1))
        self.assertEqual((matched.precision, matched.recall), (Fraction(1, 2), Fraction(2, 3)))
        self.assertEqual(matched.signed_error_samples, (-1, -2))
        self.assertEqual(matched.mean_absolute_error_ms, Fraction(3, 2))
        self.assertEqual(matched.p95_absolute_error_ms, 2)
        empty = score_onsets((), (), RATE, tolerance_s=Fraction(1, 100))
        self.assertIsNone(empty.precision)
        self.assertIsNone(empty.recall)
        self.assertIsNone(empty.mean_absolute_error_ms)


class ClockTests(unittest.TestCase):
    def test_tempo_change_with_causal_reacquisition_and_stale_grid(self):
        fixture = tempo_fixture()
        onsets = detect_onsets(fixture.samples, RATE)
        self.assertEqual(tuple(event.sample for event in onsets), fixture.reference_samples)
        self.assertEqual(max(event.decision_sample + 1 - event.sample for event in onsets), 16)
        series = track_tempo(onsets, RATE, clock=CLOCK)
        self.assertEqual(series[0].status, "acquiring")
        self.assertEqual(series[3].grid.bpm, 120)
        self.assertEqual(series[7].status, "irregular_or_changed")
        self.assertIsNone(series[7].grid)
        self.assertEqual(series[9].grid.bpm, 150)
        self.assertEqual(series[9].grid.available_s - fixture.change_at_s, Fraction(601, 500))
        just_before = series[3].grid.available_s - Fraction(1, RATE)
        self.assertIsNone(estimate_tempo(onsets, RATE, clock=CLOCK, as_of_s=just_before).grid)
        self.assertEqual(estimate_tempo(onsets, RATE, clock=CLOCK, as_of_s=Fraction(8)).status, "estimate_stale")
        self.assertEqual(estimate_tempo((), RATE, clock=CLOCK, as_of_s=Fraction(1)).status, "no_available_onsets")
        with self.assertRaisesRegex(ValueError, "must_increase"):
            track_tempo((Onset(10, 11, .2, 2.), Onset(9, 12, .2, 2.)), RATE, clock=CLOCK)

    def test_midi_start_continue_stop_loss_and_presentation_clock(self):
        fixture = midi_fixture()
        at = Fraction(46, 48)
        midi = midi_clock(fixture, clock=CLOCK, at_s=at)
        self.assertEqual((midi.status, midi.bpm, midi.max_jitter_s), ("transport_aligned", 120, 0))
        self.assertEqual(beat_phase(midi.grid, at, clock=CLOCK).phase, Fraction(11, 12))
        self.assertEqual(beat_phase(midi.grid, at, clock="different").status, "clock_domain_mismatch")
        self.assertEqual(beat_phase(midi.grid, at - Fraction(1, 100), clock=CLOCK).status, "grid_not_yet_available")
        plan = plan_presentations(midi.grid, earliest_s=at, clock=CLOCK, fps=Fraction(60), presentation_delay_s=Fraction(3, 100))
        self.assertEqual(len(plan.scheduled), 1)
        item = plan.scheduled[0]
        self.assertEqual((item.beat_s, item.render_frame, item.estimated_error_s), (1, 59, Fraction(1, 75)))
        self.assertEqual(midi_clock(fixture, clock=CLOCK, at_s=Fraction(2)).status, "clock_stale")
        no_start = (replace(fixture[0], kind=MidiKind.CONTINUE), *fixture[1:])
        self.assertEqual(midi_clock(no_start, clock=CLOCK, at_s=at).status, "tempo_only_phase_unknown")
        dropped_early = (*fixture[:4], *fixture[5:])
        damaged = midi_clock(dropped_early, clock=CLOCK, at_s=at)
        self.assertEqual(damaged.status, "tempo_only_phase_unknown")
        self.assertIsNone(damaged.grid)
        stopped = (*fixture, MidiEvent(Fraction(1), MidiKind.STOP))
        self.assertEqual(midi_clock(stopped, clock=CLOCK, at_s=Fraction(1)).status, "stopped_or_waiting_for_transport")
        with self.assertRaisesRegex(ValueError, "duplicate_midi_tick"):
            midi_clock((*fixture[:2], fixture[1], *fixture[2:]), clock=CLOCK, at_s=at)

    def test_presentation_does_not_schedule_before_evidence_or_after_holdover(self):
        grid = BeatGrid("ref", 0, Fraction(1, 4), Fraction(1, 3), Fraction(6), GridBasis.AUDIO_ONSETS)
        # With one render frame per second several beats share a frame index.
        plan = plan_presentations(grid, earliest_s=0, clock="ref", fps=1, presentation_delay_s=0, limit=8)
        self.assertGreater(plan.coincident_render_frames, 0)
        self.assertTrue(all(item.estimated_present_s >= grid.available_s for item in plan.scheduled))
        self.assertEqual(plan_presentations(grid, earliest_s=6, clock="ref", fps=60, presentation_delay_s=0).status,
                         "grid_stale")


class RoutingAndVisualTests(unittest.TestCase):
    def test_exact_input_channel_routing_and_callback_latency(self):
        interface = RevisionKey("fixture", "interface", "rev-2")
        route = InputRoute(interface, "in-1", InputKind.MICROPHONE, 1, 48_000, 2, "audio-adc")
        analysis = Analysis(48_000, 1024, 256)
        self.assertEqual(assess_route(route, analysis, clock="audio-adc").status, "declared_route_matches")
        other = replace(route, sample_rate_hz=44_100, channel_index=2, clock="other")
        self.assertEqual(assess_route(other, analysis, clock="audio-adc").reasons,
                         ("sample_rate_conversion_required", "channel_outside_interface_inventory",
                          "clock_domain_alignment_required"))
        self.assertEqual(assess_route(replace(route, channels=None), analysis, clock="audio-adc").status, "input_unverified")
        block = PCMBlock(interface, "in-1", 48_000, 2, "audio-adc", 500, (.2, -.2, .5, -.5))
        self.assertEqual(select_channel(block, route, analysis, clock="audio-adc").samples, (-.2, -.5))
        with self.assertRaisesRegex(ValueError, "exact_route"):
            select_channel(replace(block, input_label="in-2"), route, analysis, clock="audio-adc")
        span = window_timing(analysis, Buffer(480), 0, clock="audio-adc")
        self.assertEqual((span.centre_sample, span.last_boundary_sample, span.callback_boundary_sample), (512, 1024, 1440))
        empty = reaction_budget(span, PathStages(), target_ms=Fraction(40))
        self.assertEqual(empty.interpretation, "incomplete")
        self.assertIsNone(empty.total_ms)
        stages = PathStages(
            LatencyStage("ADC", Fraction(1, 500), TimingBasis.ESTIMATED, "synthetic"),
            LatencyStage("compute", Fraction(1, 1000), TimingBasis.MEASURED, "synthetic trial"),
            LatencyStage("transport", Fraction(0), TimingBasis.ESTIMATED, "same process"),
            LatencyStage("display", Fraction(1, 60), TimingBasis.ESTIMATED, "one fixture frame"),
        )
        result = reaction_budget(span, stages, target_ms=Fraction(40))
        self.assertEqual((result.total_ms, result.margin_ms, result.measured_subtotal_ms), (39, 1, 1))

    def test_visual_controls_confirm_events_and_respect_cooldown(self):
        truth = (1600, 3200, 6000)
        samples = impulses(7200, truth, 120, .72)
        block = MonoBlock(8000, RATE, CLOCK, samples)
        result = analyze_reactive(block, Analysis(RATE, 512, 128), BANDS, MAPPINGS,
                                  scene_gate=SceneGate(.2, .8, Fraction(3, 10)))
        self.assertEqual(tuple(event.sample for event in result.onsets), tuple(8000 + value for value in truth))
        observed = [frame for frame in result.frames if frame.confirmed_onset]
        self.assertEqual(len(observed), 3)
        self.assertEqual([frame.scene_change_candidate for frame in observed], [True, False, True])
        self.assertTrue(all(frame.available_sample > event.decision_sample
                            for frame, event in zip(observed, result.onsets, strict=True)))
        self.assertTrue(all(0 <= item.value <= 1 for frame in result.frames for item in frame.parameters))
        self.assertEqual(len(result.frames[0].parameters), 5)
        with self.assertRaisesRegex(ValueError, "sample_rate"):
            analyze_reactive(block, Analysis(48_000, 512, 128), BANDS, MAPPINGS)

    def test_osc_exact_address_freshness_and_fallback_cannot_trigger(self):
        osc = OscControl("/fixture/intent", CLOCK, -1., 1.)
        high = osc.normalize(OscValue(osc.address, CLOCK, Fraction(1, 100), 2.))
        self.assertEqual((high.normalized, high.clipped), (1., True))
        with self.assertRaisesRegex(ValueError, "literal_osc_address_required"):
            replace(osc, address="/fixture/*")
        with self.assertRaisesRegex(ValueError, "address_or_clock"):
            osc.normalize(OscValue(osc.address, "other-clock", 0, .4))
        mapping = Mapping(Parameter.SCENE, FeatureInput(Feature.OSC), 0., 1., fallback=.9)
        result = analyze_reactive(MonoBlock(0, RATE, CLOCK, (0.,) * 1024), Analysis(RATE, 128, 128), (),
                                  (mapping,), scene_gate=SceneGate(.2, .8, Fraction(1, 50)),
                                  osc=(high,), osc_hold_s=Fraction(1, 50))
        self.assertEqual(sum(frame.scene_change_candidate for frame in result.frames), 1)
        self.assertFalse(result.frames[-1].parameters[0].feature_available)
        self.assertEqual(result.frames[-1].parameters[0].value, .9)
        self.assertFalse(result.frames[-1].scene_change_candidate)
        power = Mapping(Parameter.GEOMETRY, FeatureInput(Feature.BAND_POWER, "test"), -48., 0., scale=Scale.DBFS)
        self.assertTrue(map_value(power, 10**12).clamped)
        self.assertEqual(map_value(power, 0.).value, 0.)

    def test_report_known_tones_noise_tempos_and_above_full_scale(self):
        report = evaluation()
        self.assertTrue(report["reference_checks_passed"])
        self.assertEqual(report["tone_probe"]["dominant_bin_absolute_error_hz"], 0)
        self.assertEqual(report["tempo_change"]["new_absolute_bpm_error"], 0)
        self.assertEqual(report["level_trials"]["over_full_scale"]["signal"]["at_or_over_full_scale"], 1800)
        self.assertEqual(report["level_trials"]["quiet"]["detection"]["p95_absolute_error_ms"], Fraction(1, 8))
        for kind in ("silence", "steady_noise"):
            with self.subTest(kind=kind):
                self.assertEqual(report["level_trials"][kind]["onset_count"], 0)
                self.assertIsNone(report["level_trials"][kind]["tempo"]["grid"])
        self.assertEqual(detect_onsets(sine(8000, RATE, Fraction(125), .7), RATE), ())

    def test_illustrative_host_guides_require_exact_catalogue_review(self):
        recipe, *_ = RECIPES
        self.assertEqual({item.product for item in RECIPES}, {"touchdesigner", "resolume", "webgl"})
        self.assertEqual(recipe.basis, "illustrative_signal_logic")
        release = ReleaseKey("touchdesigner", "fixture", "synthetic-1")
        environment = Environment("SyntheticOS", "1.0", "x86_64", Deployment.STANDALONE)
        product = Product("touchdesigner", (Label("Synthetic host", "en"),),
                          (Edition("fixture", (Label("Fixture edition", "en"),)),), None)
        question = Question(release, environment, Facet.WORKFLOW, "sound_reactive_mapping")
        observed = Fact("synthetic_example", question, Basis.TESTED, True, "Synthetic fixture scope.",
                        date(2026, 8, 1), date(2027, 1, 1))
        cat = Catalog((product,), (Release(release, None),), (observed,))
        answer = recipe_compatibility(recipe, release, environment, cat, on=date(2026, 9, 1))
        self.assertEqual(answer.reason, "review_journal_required")
        self.assertIsNone(answer.supported)
        changed = replace(environment, os_version="2.0")
        self.assertEqual(recipe_compatibility(recipe, release, changed, cat, on=date(2026, 9, 1)).reason,
                         "exact_environment_or_topic_unrecorded")
