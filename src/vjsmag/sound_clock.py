"""Causal tempo candidates, beat-grid timing and synthetic MIDI Clock diagnostics."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import ceil, floor
from statistics import median

from .lineage import text
from .signal_budget import nonnegative, positive
from .sound_dsp import Onset, sample_rate

MIDI_CLOCKS_PER_QUARTER = 24


class GridBasis(StrEnum):
    AUDIO_ONSETS = "estimated_onset_pulse"
    MIDI_CLOCK = "observed_midi_clock"


@dataclass(frozen=True)
class BeatGrid:
    clock: str
    anchor_s: Fraction
    period_s: Fraction
    available_s: Fraction
    expires_s: Fraction
    basis: GridBasis

    def __post_init__(self) -> None:
        text(self.clock, limit=128)
        anchor, available, expiry = map(nonnegative, (self.anchor_s, self.available_s, self.expires_s))
        period = positive(self.period_s)
        if not anchor <= available < expiry or type(self.basis) is not GridBasis:
            raise ValueError("invalid_beat_grid_time_range")
        object.__setattr__(self, "anchor_s", anchor)
        object.__setattr__(self, "period_s", period)
        object.__setattr__(self, "available_s", available)
        object.__setattr__(self, "expires_s", expiry)

    @property
    def bpm(self) -> Fraction:
        return 60 / self.period_s


@dataclass(frozen=True)
class TempoConfig:
    min_bpm: Fraction = Fraction(65)
    max_bpm: Fraction = Fraction(185)
    minimum_intervals: int = 3
    recent_intervals: int = 6
    tolerance: Fraction = Fraction(1, 10)
    holdover_beats: int = 2

    def __post_init__(self) -> None:
        lo, hi, tol = positive(self.min_bpm), positive(self.max_bpm), positive(self.tolerance)
        if (not 20 <= lo < hi <= 400 or tol > Fraction(1, 4)
                or type(self.minimum_intervals) is not int or type(self.recent_intervals) is not int
                or not 2 <= self.minimum_intervals <= self.recent_intervals <= 16
                or type(self.holdover_beats) is not int or not 1 <= self.holdover_beats <= 4):
            raise ValueError("invalid_tempo_consensus_parameters")
        object.__setattr__(self, "min_bpm", lo)
        object.__setattr__(self, "max_bpm", hi)
        object.__setattr__(self, "tolerance", tol)


@dataclass(frozen=True)
class TempoUpdate:
    onset_sample: int
    available_sample: int
    status: str
    consistent_intervals: int
    max_relative_deviation: Fraction | None
    grid: BeatGrid | None


def track_tempo(onsets: tuple[Onset, ...], rate_hz: int, *, clock: str,
                config: TempoConfig = TempoConfig()) -> tuple[TempoUpdate, ...]:
    """Use a stable suffix of intervals. Ambiguous changes withhold a new grid."""
    text(clock, limit=128)
    rate = sample_rate(rate_hz)
    if type(onsets) is not tuple or len(onsets) > 4096:
        raise ValueError("bounded_onset_event_series_required")
    if any(a.sample >= b.sample or a.decision_sample >= b.decision_sample for a, b in zip(onsets, onsets[1:])):
        raise ValueError("onset_and_decision_times_must_increase")
    updates = []
    intervals = []
    for index, event in enumerate(onsets):
        if index:
            intervals.append(Fraction(event.sample - onsets[index - 1].sample, rate))
        recent = intervals[-config.recent_intervals:]
        status = "acquiring" if len(recent) < config.minimum_intervals else "irregular_or_changed"
        support = 0
        deviation = None
        grid = None
        for size in range(len(recent), config.minimum_intervals - 1, -1):
            suffix = recent[-size:]
            pace = Fraction(median(suffix))
            spread = max(abs(period - pace) / pace for period in suffix)
            if config.min_bpm <= 60 / pace <= config.max_bpm and spread <= config.tolerance:
                anchor = Fraction(event.sample, rate)
                available = Fraction(event.decision_sample + 1, rate)
                expiry = anchor + config.holdover_beats * pace
                if available < expiry:
                    grid = BeatGrid(clock, anchor, pace, available, expiry, GridBasis.AUDIO_ONSETS)
                    status, support, deviation = "pulse_estimated", size, spread
                else:
                    status = "estimate_already_stale"
                break
        updates.append(TempoUpdate(event.sample, event.decision_sample + 1, status, support, deviation, grid))
    return tuple(updates)


@dataclass(frozen=True)
class TempoEstimate:
    status: str
    grid: BeatGrid | None


def estimate_tempo(onsets: tuple[Onset, ...], rate_hz: int, *, clock: str, as_of_s: Fraction,
                   config: TempoConfig = TempoConfig()) -> TempoEstimate:
    """Summarize only observations available by the requested timestamp."""
    rate = sample_rate(rate_hz)
    now = nonnegative(as_of_s)
    updates = tuple(update for update in track_tempo(onsets, rate, clock=clock, config=config)
                    if Fraction(update.available_sample, rate) <= now)
    if not updates:
        return TempoEstimate("no_available_onsets", None)
    latest = updates[-1]
    if latest.grid is not None and now >= latest.grid.expires_s:
        return TempoEstimate("estimate_stale", None)
    return TempoEstimate(latest.status, latest.grid)


@dataclass(frozen=True)
class Phase:
    status: str
    beat_index: int | None
    phase: Fraction | None


def beat_phase(grid: BeatGrid, at_s: Fraction, *, clock: str) -> Phase:
    now = nonnegative(at_s)
    if clock != grid.clock:
        return Phase("clock_domain_mismatch", None, None)
    if now < grid.available_s:
        return Phase("grid_not_yet_available", None, None)
    if now >= grid.expires_s:
        return Phase("grid_stale", None, None)
    position = (now - grid.anchor_s) / grid.period_s
    beat = floor(position)
    return Phase("available", beat, position - beat)


@dataclass(frozen=True)
class Presentation:
    beat_s: Fraction
    render_frame: int
    estimated_present_s: Fraction
    estimated_error_s: Fraction


@dataclass(frozen=True)
class PresentationPlan:
    status: str
    scheduled: tuple[Presentation, ...]
    coincident_render_frames: int


def plan_presentations(grid: BeatGrid, *, earliest_s: Fraction, clock: str, fps: Fraction,
                       presentation_delay_s: Fraction, limit: int = 4) -> PresentationPlan:
    """Plan a visual request on each eligible beat, using an explicit presentation delay."""
    rate, delay = positive(fps), nonnegative(presentation_delay_s)
    earliest = max(nonnegative(earliest_s), grid.available_s)
    if not 1 <= rate <= 240 or type(limit) is not int or not 1 <= limit <= 16:
        raise ValueError("bounded_render_cadence_and_beat_count_required")
    if grid.clock != clock:
        return PresentationPlan("clock_domain_mismatch", (), 0)
    if earliest >= grid.expires_s:
        return PresentationPlan("grid_stale", (), 0)
    first = max(0, ceil((earliest + delay - grid.anchor_s) / grid.period_s))
    result = []
    collisions = 0
    used = set()
    for beat in range(first, first + limit):
        target = grid.anchor_s + beat * grid.period_s
        if target >= grid.expires_s:
            break
        frame = ceil((target - delay) * rate)
        actual = frame / rate + delay
        if actual >= grid.expires_s:
            break
        if frame in used:
            collisions += 1
        else:
            used.add(frame)
            result.append(Presentation(target, frame, actual, actual - target))
    return PresentationPlan("planned" if result else "no_render_slot_within_holdover", tuple(result), collisions)


class MidiKind(StrEnum):
    START = "start"
    STOP = "stop"
    CONTINUE = "continue"
    TICK = "clock"


@dataclass(frozen=True)
class MidiEvent:
    at_s: Fraction
    kind: MidiKind

    def __post_init__(self) -> None:
        object.__setattr__(self, "at_s", nonnegative(self.at_s))
        if type(self.kind) is not MidiKind:
            raise ValueError("invalid_midi_transport_event")


@dataclass(frozen=True)
class MidiClock:
    status: str
    bpm: Fraction | None
    max_jitter_s: Fraction | None
    grid: BeatGrid | None


def midi_clock(events: tuple[MidiEvent, ...], *, clock: str, at_s: Fraction,
               tolerance: Fraction = Fraction(1, 5)) -> MidiClock:
    """Analyze MIDI Clock receipts. Timing gaps withhold phase until a new Start."""
    text(clock, limit=128)
    now, tolerance = nonnegative(at_s), positive(tolerance)
    if (type(events) is not tuple or len(events) > 16_384 or tolerance > Fraction(1, 3)
            or any(a.at_s > b.at_s for a, b in zip(events, events[1:]))):
        raise ValueError("invalid_midi_clock_timeline")
    active = phase_known = False
    last: Fraction | None = None
    periods: list[Fraction] = []
    tick_index = -1
    for event in events:
        if event.at_s > now:
            break
        if event.kind in (MidiKind.START, MidiKind.CONTINUE):
            active = True
            phase_known = event.kind is MidiKind.START
            periods.clear()
            last = None
            tick_index = -1
        elif event.kind is MidiKind.STOP:
            active = False
        elif active:
            tick_index += 1
            if last is not None:
                interval = event.at_s - last
                if interval <= 0:
                    raise ValueError("duplicate_midi_tick_timestamp")
                if len(periods) >= 6:
                    baseline = Fraction(median(periods))
                    if abs(interval - baseline) > tolerance * baseline:
                        phase_known = False
                periods.append(interval)
                if len(periods) > MIDI_CLOCKS_PER_QUARTER:
                    periods.pop(0)
                if phase_known and len(periods) == MIDI_CLOCKS_PER_QUARTER:
                    baseline = Fraction(median(periods))
                    if any(abs(value - baseline) > tolerance * baseline for value in periods):
                        phase_known = False
            last = event.at_s
    if not active:
        return MidiClock("stopped_or_waiting_for_transport", None, None, None)
    if last is None or len(periods) < MIDI_CLOCKS_PER_QUARTER:
        return MidiClock("waiting_for_consistent_ticks", None, None, None)
    tick = Fraction(median(periods))
    expires = last + 3 * tick
    if now >= expires:
        return MidiClock("clock_stale", None, None, None)
    jitter = max(abs(period - tick) for period in periods)
    if jitter > tick * tolerance:
        return MidiClock("irregular_clock", None, jitter, None)
    quarter = tick * MIDI_CLOCKS_PER_QUARTER
    if not phase_known:
        return MidiClock("tempo_only_phase_unknown", 60 / quarter, jitter, None)
    anchor = last - (tick_index % MIDI_CLOCKS_PER_QUARTER) * tick
    if anchor < 0:
        return MidiClock("tempo_only_phase_unknown", 60 / quarter, jitter, None)
    return MidiClock("transport_aligned", 60 / quarter, jitter, BeatGrid(clock, anchor, quarter, last, expires,
                                                                        GridBasis.MIDI_CLOCK))
