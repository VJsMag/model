"""Non-musical synthetic signals and reproducible sound-reactive reference reports."""

import argparse
from dataclasses import asdict, dataclass
from fractions import Fraction
import json
from math import pi, sin
from random import Random

from .lineage import RevisionKey
from .signal_budget import LatencyStage, TimingBasis
from .sound_clock import MidiEvent, MidiKind, estimate_tempo, midi_clock, plan_presentations
from .sound_dsp import (
    MAX_SAMPLES, Analysis, Band, Window, band_energy, detect_onsets, power_spectrum, sample_rate, sample_value, signal_level,
)
from .sound_guides import RECIPES
from .sound_metrics import score_onsets
from .sound_routing import Buffer, MonoBlock, PathStages, reaction_budget, window_timing
from .sound_visual import Curve, Feature, FeatureInput, Mapping, Parameter, Scale, SceneGate, analyze_reactive

RATE = 8000
CLOCK = "synthetic-monotonic"
BANDS = (Band("low", Fraction(20), Fraction(250)), Band("mid", Fraction(250), Fraction(2000)),
         Band("high", Fraction(2000), Fraction(4000)))
MAPPINGS = (
    Mapping(Parameter.BRIGHTNESS, FeatureInput(Feature.RMS), -48., -10., .05, .9, .05, Scale.DBFS, Curve.SMOOTHSTEP),
    Mapping(Parameter.PARTICLES, FeatureInput(Feature.BAND_POWER, "mid"), -55., -12., .1, .9, .1, Scale.DBFS),
    Mapping(Parameter.GEOMETRY, FeatureInput(Feature.BAND_POWER, "high"), -60., -20., .15, .75, .15, Scale.DBFS),
    Mapping(Parameter.SPEED, FeatureInput(Feature.TEMPO), 70., 175., .15, .85, .3),
    Mapping(Parameter.SCENE, FeatureInput(Feature.ONSET), 0., 1.),
)


def _length(frames: int) -> None:
    if type(frames) is not int or not 0 <= frames <= MAX_SAMPLES:
        raise ValueError("synthetic_fixture_length_out_of_bounds")


def sine(frames: int, rate_hz: int, frequency_hz: Fraction, amplitude: float) -> tuple[float, ...]:
    _length(frames)
    rate = sample_rate(rate_hz)
    sample_value(amplitude)
    if type(frequency_hz) is not Fraction or not 0 < frequency_hz < Fraction(rate, 2):
        raise ValueError("synthetic_tone_requires_frequency_below_nyquist")
    step = 2 * pi * float(frequency_hz / rate)
    return tuple(amplitude * sin(step * index) for index in range(frames))


def white_noise(frames: int, seed: int, amplitude: float) -> tuple[float, ...]:
    _length(frames)
    sample_value(amplitude)
    if type(seed) is not int or not 0 <= seed < 2**32 or amplitude < 0:
        raise ValueError("bounded_noise_seed_and_amplitude_required")
    rng = Random(seed)
    return tuple((2 * rng.random() - 1) * amplitude for _ in range(frames))


def impulses(frames: int, times: tuple[int, ...], width: int, level: float) -> tuple[float, ...]:
    """Rectangular timing probes. No score, sampled recording or musical material."""
    _length(frames)
    sample_value(level)
    if type(width) is not int or width < 1:
        raise ValueError("positive_pulse_width_required")
    signal = [0.] * frames
    last_end = 0
    for index in times:
        if type(index) is not int or not last_end <= index <= frames - width:
            raise ValueError("pulse_positions_must_be_ordered_and_nonoverlapping")
        signal[index:index + width] = [level] * width
        last_end = index + width
    return tuple(signal)


@dataclass(frozen=True)
class TempoFixture:
    samples: tuple[float, ...]
    reference_samples: tuple[int, ...]
    change_at_s: Fraction


def tempo_fixture(*, gain: float = 1., noise_level: float = .012) -> TempoFixture:
    sample_value(gain)
    if not 0 < gain <= 8:
        raise ValueError("bounded_synthetic_test_gain_required")
    beats_120 = tuple(Fraction(i, 2) for i in range(1, 8))
    beats_150 = tuple(Fraction(7, 2) + Fraction(2 * i, 5) for i in range(1, 9))
    times = tuple(int(beat * RATE) for beat in beats_120 + beats_150)
    frames = 56_000
    pulses = impulses(frames, times, 120, .72 * gain)
    noise = white_noise(frames, 48, noise_level)
    return TempoFixture(tuple(pulse + floor for pulse, floor in zip(pulses, noise, strict=True)), times, Fraction(7, 2))


def tone_fixture() -> tuple[float, ...]:
    low = sine(1024, RATE, Fraction(125), .6)
    mid = sine(1024, RATE, Fraction(1000), .25)
    return tuple(a + b for a, b in zip(low, mid, strict=True))


def midi_fixture() -> tuple[MidiEvent, ...]:
    return (MidiEvent(Fraction(0), MidiKind.START),
            *(MidiEvent(Fraction(index, 48), MidiKind.TICK) for index in range(48)))


def _tempo_report() -> tuple[dict[str, object], bool]:
    fixture = tempo_fixture()
    block = MonoBlock(0, RATE, CLOCK, fixture.samples)
    reaction = analyze_reactive(block, Analysis(RATE, 512, 128), BANDS, MAPPINGS,
                                scene_gate=SceneGate(.2, .8, Fraction(1, 2)))
    score = score_onsets(fixture.reference_samples, tuple(event.sample for event in reaction.onsets), RATE,
                         tolerance_s=Fraction(1, 100))
    before = estimate_tempo(reaction.onsets, RATE, clock=CLOCK, as_of_s=Fraction(3))
    after = estimate_tempo(reaction.onsets, RATE, clock=CLOCK, as_of_s=Fraction(13, 2))
    initial_bpm = before.grid.bpm if before.grid is not None else None
    change_bpm = after.grid.bpm if after.grid is not None else None
    relock = next((Fraction(update.available_sample, RATE) for update in reaction.tempo
                   if update.grid is not None and abs(update.grid.bpm - 150) <= 1
                   and update.grid.anchor_s >= fixture.change_at_s), None)
    changes = [asdict(update) for update in reaction.tempo]
    passed = (initial_bpm is not None and abs(initial_bpm - 120) <= 1 and change_bpm is not None and abs(change_bpm - 150) <= 1
              and score.true_positives == len(fixture.reference_samples) and not score.false_positives)
    return {
        "reference_onset_samples": fixture.reference_samples,
        "change_anchor_s": fixture.change_at_s,
        "first_new_period_bpm": 150,
        "initial_expected_bpm": 120,
        "before": asdict(before),
        "after": asdict(after),
        "initial_absolute_bpm_error": abs(initial_bpm - 120) if initial_bpm is not None else None,
        "new_absolute_bpm_error": abs(change_bpm - 150) if change_bpm is not None else None,
        "relock_delay_ms": (relock - fixture.change_at_s) * 1000 if relock is not None else None,
        "onsets": tuple(map(asdict, reaction.onsets)),
        "detection": asdict(score),
        "max_confirmation_delay_ms": max((Fraction(1000 * (x.decision_sample + 1 - x.sample), RATE)
                                         for x in reaction.onsets), default=None),
        "tempo_updates": changes,
        "scene_change_candidates_s": tuple(frame.nominal_time_s for frame in reaction.frames if frame.scene_change_candidate),
        "preview_control_frame_count": len(reaction.frames),
    }, passed


def _level_trials() -> tuple[dict[str, object], bool]:
    report: dict[str, object] = {}
    checks = []
    for label, gain in (("quiet", .15), ("nominal", 1.), ("over_full_scale", 2.5)):
        fixture = tempo_fixture(gain=gain)
        events = detect_onsets(fixture.samples, RATE)
        score = score_onsets(fixture.reference_samples, tuple(item.sample for item in events), RATE,
                             tolerance_s=Fraction(1, 100))
        level = signal_level(fixture.samples)
        report[label] = {"signal": asdict(level), "detection": asdict(score)}
        checks.append(score.precision == score.recall == 1 and score.p95_absolute_error_ms is not None
                      and score.p95_absolute_error_ms <= Fraction(1, 4)
                      and (level.at_or_over_full_scale > 0) == (label == "over_full_scale"))
    for label, samples in (("silence", (0.,) * 32_000), ("steady_noise", white_noise(32_000, 48, .12))):
        events = detect_onsets(samples, RATE)
        report[label] = {"signal": asdict(signal_level(samples)), "onset_count": len(events),
                         "tempo": asdict(estimate_tempo(events, RATE, clock=CLOCK, as_of_s=Fraction(4)))}
        checks.append(not events)
    return report, all(checks)


def evaluation() -> dict[str, object]:
    signal = tone_fixture()
    spectrum = power_spectrum(signal, RATE, Window.RECTANGULAR)
    bands = band_energy(spectrum, BANDS)
    dominant = spectrum.peak_hz()
    tone_error = None if dominant is None else abs(dominant - 125)
    power_error = abs(sum(spectrum.bin_mean_square) - .21125)
    tempo, tempo_passed = _tempo_report()
    levels, levels_passed = _level_trials()
    position = Fraction(46, 48)
    midi = midi_clock(midi_fixture(), clock=CLOCK, at_s=position)
    plan = plan_presentations(midi.grid, earliest_s=position, clock=CLOCK, fps=Fraction(60),
                              presentation_delay_s=Fraction(3, 100)) if midi.grid is not None else None
    route_timing = window_timing(Analysis(48_000, 1024, 256), Buffer(480), 0, clock=CLOCK)
    path = PathStages(
        input_device=LatencyStage("synthetic input conversion", Fraction(1, 500), TimingBasis.ESTIMATED, "fixture assumption"),
        computation=LatencyStage("synthetic DSP computation", Fraction(1, 1000), TimingBasis.ESTIMATED, "fixture assumption"),
        control_delivery=LatencyStage("synthetic local delivery", Fraction(0), TimingBasis.ESTIMATED, "fixture assumption"),
        presentation=LatencyStage("synthetic rendering", Fraction(1, 60), TimingBasis.ESTIMATED, "one fixture frame"),
    )
    return {
        "status": "synthetic_reference_only",
        "reference_checks_passed": (tone_error == 0 and power_error < 1e-12 and tempo_passed and levels_passed
                                    and midi.bpm == 120 and plan is not None and len(plan.scheduled) == 1
                                    and 0 <= plan.scheduled[0].estimated_error_s < Fraction(1, 60)),
        "tone_probe": {"sample_rate_hz": RATE, "window_frames": spectrum.fft_size, "bin_width_hz": spectrum.bin_width_hz,
                       "dominant_bin_hz": dominant, "dominant_bin_absolute_error_hz": tone_error,
                       "total_mean_square": sum(spectrum.bin_mean_square), "mean_square_absolute_error": power_error,
                       "bands": tuple(map(asdict, bands))},
        "tempo_change": tempo,
        "level_trials": levels,
        "midi_clock": asdict(midi),
        "beat_presentation_plan": asdict(plan) if plan is not None else None,
        "latency": asdict(reaction_budget(route_timing, path, target_ms=Fraction(40))),
    }


def _json_value(value: object) -> object:
    if type(value) is Fraction:
        return {"numerator": value.numerator, "denominator": value.denominator}
    raise TypeError("unsupported_sound_report_value")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", choices=("evaluate", "mappings", "guides"), default="evaluate", nargs="?")
    option = parser.parse_args(argv).artifact
    status = 0
    if option == "guides":
        report: object = tuple(map(asdict, RECIPES))
    elif option == "mappings":
        report = {"revision": asdict(RevisionKey("synthetic-sound", "mappings", "r1")),
                  "mappings": tuple(map(asdict, MAPPINGS))}
    else:
        result = evaluation()
        report = result
        status = 0 if result["reference_checks_passed"] is True else 1
    print(json.dumps(report, default=_json_value, sort_keys=True, indent=2, allow_nan=False))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
