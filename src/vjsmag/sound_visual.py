"""Map cue-relative audio features to bounded artistic controls without actuating outputs."""

from dataclasses import dataclass, replace
from enum import StrEnum
from fractions import Fraction
from math import log10

from .lineage import text
from .signal_budget import nonnegative
from .sound_clock import TempoConfig, TempoUpdate, beat_phase, track_tempo
from .sound_dsp import (
    Analysis, Band, BandEnergy, EnvelopeTimes, FeatureFrame, Onset, OnsetConfig, SignalLevel, analyze_windows,
    detect_onsets, envelope_follow, sample_value, signal_level,
)
from .sound_routing import MonoBlock, OscLevel, bounded_mono


class Feature(StrEnum):
    RMS = "rms"
    ENVELOPE = "amplitude_envelope"
    BAND_POWER = "band_mean_square"
    ONSET = "confirmed_onset"
    BEAT = "beat_phase"
    TEMPO = "estimated_bpm"
    OSC = "explicit_osc_control"


class Parameter(StrEnum):
    BRIGHTNESS = "brightness"
    PARTICLES = "particle_dynamics"
    GEOMETRY = "geometry"
    SPEED = "animation_speed"
    SCENE = "scene_change_gate"


class Scale(StrEnum):
    LINEAR = "linear"
    DBFS = "dbfs"


class Curve(StrEnum):
    LINEAR = "linear"
    SMOOTHSTEP = "smoothstep"


@dataclass(frozen=True)
class FeatureInput:
    kind: Feature
    band: str | None = None

    def __post_init__(self) -> None:
        if type(self.kind) is not Feature or (self.kind is Feature.BAND_POWER) != (self.band is not None):
            raise ValueError("band_feature_requires_one_named_band")
        if self.band is not None:
            text(self.band, limit=64)


@dataclass(frozen=True)
class Mapping:
    target: Parameter
    source: FeatureInput
    input_low: float
    input_high: float
    output_low: float = 0.
    output_high: float = 1.
    fallback: float = 0.
    scale: Scale = Scale.LINEAR
    curve: Curve = Curve.LINEAR

    def __post_init__(self) -> None:
        for value in (self.input_low, self.input_high, self.output_low, self.output_high, self.fallback):
            sample_value(value)
        if not (self.input_low < self.input_high and 0 <= self.output_low <= self.output_high <= 1
                and 0 <= self.fallback <= 1):
            raise ValueError("invalid_visual_mapping_range")
        if type(self.target) is not Parameter or type(self.scale) is not Scale or type(self.curve) is not Curve:
            raise ValueError("typed_visual_parameter_and_curve_required")
        if self.scale is Scale.DBFS and self.source.kind not in (Feature.RMS, Feature.ENVELOPE, Feature.BAND_POWER):
            raise ValueError("dbfs_only_for_level_features")


@dataclass(frozen=True)
class Mapped:
    target: Parameter
    value: float
    feature_available: bool
    clamped: bool


def map_value(mapping: Mapping, value: float | Fraction | None) -> Mapped:
    if value is None:
        return Mapped(mapping.target, mapping.fallback, False, False)
    if type(value) not in (int, float, Fraction) or not -1e15 <= value <= 1e15:
        raise ValueError("finite_bounded_visual_feature_required")
    unit = float(value)
    if mapping.scale is Scale.DBFS:
        if unit < 0:
            raise ValueError("log_level_requires_nonnegative_input")
        if unit == 0:
            return Mapped(mapping.target, mapping.output_low, True, True)
        unit = (10 if mapping.source.kind is Feature.BAND_POWER else 20) * log10(unit)
    raw = (unit - mapping.input_low) / (mapping.input_high - mapping.input_low)
    weight = min(1., max(0., raw))
    if mapping.curve is Curve.SMOOTHSTEP:
        weight = weight * weight * (3 - 2 * weight)
    return Mapped(mapping.target, mapping.output_low + (mapping.output_high - mapping.output_low) * weight,
                  True, not 0 <= raw <= 1)


@dataclass(frozen=True)
class SceneGate:
    rearm: float
    trigger: float
    cooldown_s: Fraction

    def __post_init__(self) -> None:
        sample_value(self.rearm)
        sample_value(self.trigger)
        if not 0 <= self.rearm < self.trigger <= 1:
            raise ValueError("ordered_scene_gate_thresholds_required")
        object.__setattr__(self, "cooldown_s", nonnegative(self.cooldown_s))


@dataclass(frozen=True)
class ControlFrame:
    window_centre_sample: Fraction
    available_sample: int
    nominal_time_s: Fraction
    parameters: tuple[Mapped, ...]
    confirmed_onset: bool
    scene_change_candidate: bool


@dataclass(frozen=True)
class Reaction:
    level: SignalLevel
    onsets: tuple[Onset, ...]
    tempo: tuple[TempoUpdate, ...]
    frames: tuple[ControlFrame, ...]
    clock: str
    status: str = "offline_control_preview"


@dataclass(frozen=True)
class _Features:
    rms: float
    envelope: float
    bands: tuple[BandEnergy, ...]
    onset: bool
    phase: Fraction | None
    bpm: Fraction | None
    osc: float | None

    def value(self, source: FeatureInput) -> float | Fraction | None:
        if source.kind is Feature.BAND_POWER:
            return next((band.mean_square for band in self.bands if band.band.id == source.band), None)
        return {
            Feature.RMS: self.rms, Feature.ENVELOPE: self.envelope, Feature.ONSET: float(self.onset),
            Feature.BEAT: self.phase, Feature.TEMPO: self.bpm, Feature.OSC: self.osc,
        }[source.kind]


def _snapshot(frame: FeatureFrame, envelope: tuple[float, ...], confirmed: bool, update: TempoUpdate | None,
              osc: OscLevel | None, now: Fraction, clock: str, osc_hold: Fraction) -> _Features:
    phase = None
    bpm = None
    if update is not None and update.grid is not None:
        state = beat_phase(update.grid, now, clock=clock)
        if state.status == "available":
            phase, bpm = state.phase, update.grid.bpm
    osc_value = osc.normalized if osc is not None and now - osc.timestamp_s <= osc_hold else None
    return _Features(frame.level.rms, envelope[frame.ready_after_sample - 1], frame.energy, confirmed, phase, bpm, osc_value)


def analyze_reactive(block: MonoBlock, config: Analysis, bands: tuple[Band, ...], mappings: tuple[Mapping, ...], *,
                     envelope_times: EnvelopeTimes = EnvelopeTimes(Fraction(1, 200), Fraction(2, 25)),
                     onset_config: OnsetConfig = OnsetConfig(), tempo_config: TempoConfig = TempoConfig(),
                     scene_gate: SceneGate | None = None, osc: tuple[OscLevel, ...] = (),
                     osc_hold_s: Fraction = Fraction(1, 4)) -> Reaction:
    """Preview control values at complete window boundaries, after causal onset decisions."""
    bounded_mono(block)
    if block.rate_hz != config.rate_hz:
        raise ValueError("analysis_requires_declared_sample_rate")
    if type(mappings) is not tuple or len({item.target for item in mappings}) != len(mappings):
        raise ValueError("one_mapping_per_visual_parameter_required")
    if any(item.source.kind is Feature.BAND_POWER and item.source.band not in {band.id for band in bands}
           for item in mappings):
        raise ValueError("mapping_band_not_declared")
    if (type(osc) is not tuple or len(osc) > 4096 or any(item.clock != block.clock for item in osc)
            or any(left.timestamp_s >= right.timestamp_s for left, right in zip(osc, osc[1:]))):
        raise ValueError("ordered_osc_levels_on_audio_clock_required")
    osc_hold = nonnegative(osc_hold_s)
    samples, rate = block.samples, config.rate_hz
    detections = tuple(replace(item, sample=item.sample + block.first_sample,
                               decision_sample=item.decision_sample + block.first_sample)
                       for item in detect_onsets(samples, rate, onset_config))
    tracked = track_tempo(detections, rate, clock=block.clock, config=tempo_config)
    envelope = envelope_follow(samples, rate, envelope_times)
    output = []
    tempo_index = osc_index = 0
    latest_tempo: TempoUpdate | None = None
    latest_osc: OscLevel | None = None
    last_scene: Fraction | None = None
    armed = True
    for frame in analyze_windows(samples, config, bands):
        ready = frame.ready_after_sample + block.first_sample
        time = Fraction(ready, rate)
        previous_index = tempo_index
        while tempo_index < len(tracked) and tracked[tempo_index].available_sample <= ready:
            latest_tempo = tracked[tempo_index]
            tempo_index += 1
        confirmed = tempo_index > previous_index
        while osc_index < len(osc) and osc[osc_index].timestamp_s <= time:
            latest_osc = osc[osc_index]
            osc_index += 1
        features = _snapshot(frame, envelope, confirmed, latest_tempo, latest_osc, time, block.clock, osc_hold)
        values = tuple(map_value(mapping, features.value(mapping.source)) for mapping in mappings)
        scene = next((value for value in values if value.target is Parameter.SCENE and value.feature_available), None)
        candidate = False
        if scene is not None and scene_gate is not None:
            if scene.value <= scene_gate.rearm:
                armed = True
            if armed and scene.value >= scene_gate.trigger:
                armed = False
                candidate = last_scene is None or time - last_scene >= scene_gate.cooldown_s
                if candidate:
                    last_scene = time
        output.append(ControlFrame(frame.centre_sample + block.first_sample, ready, time, values, confirmed, candidate))
    return Reaction(signal_level(samples), detections, tracked, tuple(output), block.clock)
