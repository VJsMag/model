"""Exact frame, timecode, retiming and synchronization calculations for production."""

from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from math import ceil, floor
import re

from .lineage import text
from .signal_budget import frame_delay, nonnegative, positive


class Rounding(StrEnum):
    EXACT = "exact"
    COVER = "cover_duration"
    COMPLETE = "complete_frames"
    NEAREST = "nearest_ties_up"


def frame_rate(value: int | Fraction) -> Fraction:
    rate = positive(value)
    if rate > 1000:
        raise ValueError("frame_rate_out_of_range")
    return rate


def frame_index(value: int) -> int:
    if type(value) is not int or not 0 <= value <= 10**12:
        raise ValueError("bounded_nonnegative_frame_index_required")
    return value


def frame_count(duration_s: int | Fraction, rate: int | Fraction, rounding: Rounding) -> int:
    exact = nonnegative(duration_s) * frame_rate(rate)
    if type(rounding) is not Rounding:
        raise ValueError("explicit_frame_rounding_required")
    if rounding is Rounding.EXACT and exact.denominator != 1:
        raise ValueError("duration_requires_fractional_frame")
    if rounding is Rounding.COVER:
        return frame_index(ceil(exact))
    if rounding is Rounding.NEAREST:
        return frame_index(floor(exact + Fraction(1, 2)))
    return frame_index(floor(exact))


def seconds_for_frames(frames: int, rate: int | Fraction) -> Fraction:
    return frame_delay(frame_index(frames), frame_rate(rate))


@dataclass(frozen=True)
class FrameSpan:
    """Zero-based half-open range of whole frames."""

    first: int
    end_exclusive: int

    def __post_init__(self) -> None:
        frame_index(self.first)
        frame_index(self.end_exclusive)
        if self.first >= self.end_exclusive:
            raise ValueError("nonempty_frame_span_required")

    @property
    def count(self) -> int:
        return self.end_exclusive - self.first


_DROP = {Fraction(30_000, 1001): 2, Fraction(60_000, 1001): 4}


@dataclass(frozen=True)
class TimecodeRate:
    """A frame-index label within a 24-hour cycle. Each label names one whole frame."""

    fps: Fraction
    drop_frame: bool
    nominal: int = field(init=False)

    def __post_init__(self) -> None:
        rate = frame_rate(self.fps)
        if type(self.drop_frame) is not bool:
            raise ValueError("explicit_drop_frame_mode_required")
        nominal = rate if rate.denominator == 1 else rate * Fraction(1001, 1000)
        if nominal.denominator != 1 or nominal > 99:
            raise ValueError("timecode_rate_not_supported")
        if self.drop_frame and rate not in _DROP:
            raise ValueError("drop_frame_undefined_at_rate")
        object.__setattr__(self, "fps", rate)
        object.__setattr__(self, "nominal", int(nominal))

    @property
    def skipped(self) -> int:
        return _DROP[self.fps] if self.drop_frame else 0

    @property
    def frames_per_cycle(self) -> int:
        return self.nominal * 86_400 - self.skipped * 1296

    def parse(self, label: str) -> int:
        pattern = r"([0-9]{2}):([0-9]{2}):([0-9]{2})([:;])([0-9]{2})"
        match = re.fullmatch(pattern, label) if type(label) is str else None
        if match is None:
            raise ValueError("timecode_label_required")
        hh, mm, ss, ff = (int(match[i]) for i in (1, 2, 3, 5))
        if (match[4] != (";" if self.drop_frame else ":") or not 0 <= hh < 24
                or not 0 <= mm < 60 or not 0 <= ss < 60 or not 0 <= ff < self.nominal):
            raise ValueError("timecode_fields_or_separator_invalid")
        if self.drop_frame and mm % 10 and ss == 0 and ff < self.skipped:
            raise ValueError("skipped_drop_frame_label")
        minutes = 60 * hh + mm
        skipped = self.skipped * (minutes - minutes // 10)
        return (minutes * 60 + ss) * self.nominal + ff - skipped

    def format(self, frames: int) -> str:
        value = frame_index(frames)
        if value >= self.frames_per_cycle:
            raise ValueError("timecode_requires_explicit_day_rollover")
        if self.drop_frame:
            minute = self.nominal * 60 - self.skipped
            ten, remaining = divmod(value, self.nominal * 600 - 9 * self.skipped)
            value += self.skipped * (9 * ten + max(0, (remaining - self.skipped) // minute))
        seconds, ff = divmod(value, self.nominal)
        minutes, ss = divmod(seconds, 60)
        hh, mm = divmod(minutes, 60)
        separator = ";" if self.drop_frame else ":"
        return f"{hh:02d}:{mm:02d}:{ss:02d}{separator}{ff:02d}"


@dataclass(frozen=True)
class TimecodeStart:
    rate: TimecodeRate
    label: str
    clock_reference: str
    cycle: int = 0

    def __post_init__(self) -> None:
        self.rate.parse(self.label)
        text(self.clock_reference, limit=128)
        frame_index(self.cycle)

    @property
    def frame_address(self) -> int:
        return self.cycle * self.rate.frames_per_cycle + self.rate.parse(self.label)


class Conform(StrEnum):
    KEEP_DURATION = "keep_duration"
    REINTERPRET = "reinterpret_frame_rate"


@dataclass(frozen=True)
class ConformPlan:
    source_frames: int
    output_frames: int
    source_duration_s: Fraction
    output_duration_s: Fraction
    mode: Conform
    rounding_error_s: Fraction
    audio_duration_action: str


def conform_frames(frames: int, source_fps: int | Fraction, output_fps: int | Fraction,
                   mode: Conform, *, rounding: Rounding = Rounding.EXACT) -> ConformPlan:
    if type(mode) is not Conform or type(rounding) is not Rounding:
        raise ValueError("explicit_frame_conform_required")
    before = seconds_for_frames(frames, source_fps)
    after_count = frame_count(before, output_fps, rounding) if mode is Conform.KEEP_DURATION else frames
    after = seconds_for_frames(after_count, output_fps)
    rounding_error = after - before if mode is Conform.KEEP_DURATION else Fraction(0)
    audio = "keep_duration" if before == after else (
        "review_end_trim_or_pad" if mode is Conform.KEEP_DURATION else "retime_or_edit_audio_explicitly")
    return ConformPlan(frames, after_count, before, after, mode, rounding_error, audio)


@dataclass(frozen=True)
class SyncMarker:
    """Timestamp of the same event on two tracks mapped to a declared common epoch."""

    id: str
    picture_s: Fraction
    audio_s: Fraction

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        object.__setattr__(self, "picture_s", nonnegative(self.picture_s))
        object.__setattr__(self, "audio_s", nonnegative(self.audio_s))


@dataclass(frozen=True)
class SyncEstimate:
    status: str
    first_audio_minus_picture_s: Fraction
    last_audio_minus_picture_s: Fraction
    observed_offset_change_s: Fraction
    slope_ppm: Fraction
    max_anchor_residual_s: Fraction
    clock_reference: str
    assumptions: tuple[str, ...] = (
        "All anchors denote corresponding events on a common time axis.",
        "Positive offset means the audio timestamp is later.",
        "The endpoint slope describes observed offset change. It does not identify a faulty clock.",
    )


def sync_estimate(markers: tuple[SyncMarker, ...], *, clock_reference: str,
                  offset_tolerance_s: Fraction, drift_tolerance_s: Fraction) -> SyncEstimate:
    text(clock_reference, limit=128)
    offset_limit, drift_limit = nonnegative(offset_tolerance_s), nonnegative(drift_tolerance_s)
    if not 2 <= len(markers) <= 64 or len({item.id for item in markers}) != len(markers):
        raise ValueError("distinct_sync_anchors_required")
    if any(a.picture_s >= b.picture_s or a.audio_s >= b.audio_s for a, b in zip(markers, markers[1:])):
        raise ValueError("sync_anchors_must_increase_on_both_tracks")
    first, last = markers[0], markers[-1]
    span = last.picture_s - first.picture_s
    start, end = first.audio_s - first.picture_s, last.audio_s - last.picture_s
    change = end - start
    slope = change / span
    residual = max(abs((item.audio_s - item.picture_s) - (start + (item.picture_s - first.picture_s) * slope))
                   for item in markers)
    initial_offset = abs(start) > offset_limit
    drift = abs(change) > drift_limit
    if residual > drift_limit:
        status = "inconsistent_with_linear_drift"
    elif drift:
        status = "offset_and_drift" if initial_offset else "drift"
    elif initial_offset or abs(end) > offset_limit:
        status = "offset"
    else:
        status = "within_declared_tolerances"
    return SyncEstimate(status, start, end, change, slope * 1_000_000, residual, clock_reference)
