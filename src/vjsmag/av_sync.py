"""Read-only synchronization measurements on an exact common presentation clock."""

from __future__ import annotations

from array import array
from collections.abc import Callable
from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from math import sqrt
from statistics import median
import sys

from .motion_flow import OpenCV
from .motion_temporal import transitions
from .motion_types import Audio, Clip, Point
from .sound_clock import beat_phase, track_tempo
from .sound_dsp import Onset, OnsetConfig, detect_onsets

_EVENT_LIMIT = 128
_BIN = Fraction(1, 500)
_DETECTOR_MARGIN = Fraction(1, 500)


@dataclass(frozen=True)
class Options:
    max_lag: Fraction = Fraction(3, 4)
    nominal_rate: Fraction | None = None

    def __post_init__(self) -> None:
        if (type(self.max_lag) is not Fraction or not Fraction(1, 50) <= self.max_lag <= 2
                or self.max_lag.denominator > 10**9
                or (self.nominal_rate is not None and (type(self.nominal_rate) is not Fraction
                    or not 1 <= self.nominal_rate <= 240 or self.nominal_rate.denominator > 10**9))):
            raise ValueError("invalid_av_sync_options")


@dataclass(frozen=True)
class VisualEvent:
    point: Point
    preceding: Point | None
    kind: str
    frame_interval: Fraction

    @property
    def at(self) -> Fraction:
        return self.point.seconds


@dataclass(frozen=True)
class SoundEvent:
    onset: Onset
    at: Fraction


@dataclass(frozen=True)
class Match:
    visual: VisualEvent
    audio: SoundEvent

    @property
    def offset(self) -> Fraction:
        return self.audio.at - self.visual.at


@dataclass(frozen=True)
class Correlation:
    lag: Fraction
    score: float
    rival: Fraction | None
    rival_score: float | None
    ambiguous: bool
    at_search_boundary: bool

    def record(self) -> dict:
        return {"bin_seconds": str(_BIN), "peak_lag_seconds": str(self.lag), "score": round(self.score, 6),
                "rival_lag_seconds": str(self.rival) if self.rival is not None else None,
                "rival_score": round(self.rival_score, 6) if self.rival_score is not None else None,
                "ambiguous": self.ambiguous, "at_search_boundary": self.at_search_boundary}


def detect_audio(audio: Audio) -> tuple[SoundEvent, ...]:
    values = array("h")
    values.frombytes(audio.pcm_s16le)
    if sys.byteorder != "little":
        values.byteswap()
    onsets = detect_onsets(tuple(value / 32768 for value in values), audio.rate,
                          OnsetConfig(warmup_s=Fraction(0), refractory_s=Fraction(1, 10)))
    return tuple(SoundEvent(item, audio.start + Fraction(item.sample, audio.rate)) for item in onsets)


def presentation_cadence(points: tuple[Point, ...], nominal_rate: Fraction | None) -> tuple[tuple[Fraction, ...], set[int]]:
    steps = tuple(b.seconds - a.seconds for a, b in zip(points, points[1:]))
    nominal = 1 / nominal_rate if nominal_rate is not None else median(steps)
    # A timestamp gap is observable. A missing source frame is an interpretation without a cadence declaration.
    threshold = max(nominal * Fraction(3, 2), nominal + 2 * points[0].time_base)
    return steps, {i for i, dt in enumerate(steps, 1) if dt > threshold}


def visual_events(clip: Clip, runtime: OpenCV, nominal_rate: Fraction | None = None
                  ) -> tuple[tuple[VisualEvent, ...], set[int]]:
    steps, gaps = presentation_cadence(clip.points, nominal_rate)
    frames = tuple(runtime.image(raw, clip.width, clip.height) for raw in clip.luminance)
    found, _ = transitions(runtime, frames, gaps)
    events = tuple(VisualEvent(clip.points[i], clip.points[i - 1], kind, steps[i - 1])
                   for i, kind in sorted(found.items()) if kind != "flash_return")
    return events, gaps


def cross_correlate(visual: tuple[Fraction, ...], audio: tuple[Fraction, ...], max_lag: Fraction,
                    width: Fraction) -> Correlation | None:
    """Cross-correlate sparse impulse trains with a triangular lag kernel."""
    if not visual or not audio:
        return None
    if (max(len(visual), len(audio)) > _EVENT_LIMIT or not _BIN <= width <= Fraction(1, 5)
            or not _BIN <= max_lag <= 2 or any(type(t) is not Fraction for t in (*visual, *audio))
            or any(a >= b for events in (visual, audio) for a, b in zip(events, events[1:]))):
        raise ValueError("invalid_av_correlation_input")
    radius = int(max_lag / _BIN)
    support = max(1, round(width / _BIN))
    bins = [0] * (2 * radius + 1)
    for picture in visual:
        for sound in audio:
            center = round((sound - picture) / _BIN)
            for lag in range(max(-radius, center - support + 1), min(radius, center + support - 1) + 1):
                bins[lag + radius] += support - abs(lag - center)
    peak = max(bins)
    if not peak:
        return None
    best = min((i for i, value in enumerate(bins) if value == peak), key=lambda i: (abs(i - radius), i))
    alternatives = [i for i, value in enumerate(bins) if value > 0 and abs(i - best) > 2 * support
                    and (i == 0 or value >= bins[i - 1]) and (i == len(bins) - 1 or value >= bins[i + 1])]
    rival = max(alternatives, key=bins.__getitem__) if alternatives else None
    def energy(values: tuple[Fraction, ...]) -> int:
        return sum(max(0, support - abs(round((a - b) / _BIN))) for a in values for b in values)

    normalizer = sqrt(energy(visual) * energy(audio))
    return Correlation(
        (best - radius) * _BIN, min(1., peak / normalizer),
        (rival - radius) * _BIN if rival is not None else None,
        bins[rival] / normalizer if rival is not None else None,
        rival is not None and bins[rival] * 5 >= 4 * peak,
        best in (0, len(bins) - 1),
    )


def _nearest(visual: tuple[VisualEvent, ...], audio: tuple[SoundEvent, ...],
             predict: Callable[[Fraction], Fraction], width: Fraction) -> tuple[Match, ...]:
    hits = []
    for picture in visual:
        wanted = picture.at + predict(picture.at)
        nearby = [sound for sound in audio if abs(sound.at - wanted) <= width]
        if len(nearby) != 1:
            continue
        sound, = nearby
        if sum(abs(sound.at - event.at - predict(event.at)) <= width for event in visual) == 1:
            hits.append(Match(picture, sound))
    if any(b.audio.at <= a.audio.at for a, b in zip(hits, hits[1:])):
        return ()
    return tuple(hits)


def _trend(matches: tuple[Match, ...]) -> tuple[Fraction, Fraction, Fraction]:
    origin = matches[0].visual.at
    slopes = [(b.offset - a.offset) / (b.visual.at - a.visual.at)
              for i, a in enumerate(matches) for b in matches[i + 1:] if b.visual.at - a.visual.at >= Fraction(1, 2)]
    slope = median(slopes) if slopes else Fraction(0)
    intercept = median(m.offset - slope * (m.visual.at - origin) for m in matches)
    return origin, intercept, slope


def _uncertainty(match: Match, audio: Audio) -> Fraction:
    # Resolution of a sampled picture change and the audio timestamp/onset detector.
    return match.visual.frame_interval + audio.time_base + Fraction(1, audio.rate) + _DETECTOR_MARGIN


def _drift(matches: tuple[Match, ...], audio: Audio) -> dict:
    span = matches[-1].visual.at - matches[0].visual.at
    if len(matches) < 5 or span < 3:
        return {"status": "insufficient_drift_span", "span_seconds": str(span)}
    origin, intercept, slope = _trend(matches)
    bounds = []
    residual = Fraction(0)
    for i, a in enumerate(matches):
        residual = max(residual, abs(a.offset - intercept - slope * (a.visual.at - origin)))
        for b in matches[i + 1:]:
            dt = b.visual.at - a.visual.at
            if dt >= 1:
                margin = _uncertainty(a, audio) + _uncertainty(b, audio)
                bounds.append(((b.offset - a.offset - margin) / dt, (b.offset - a.offset + margin) / dt))
    low, high = max(a for a, _ in bounds), min(b for _, b in bounds)
    if low > high:
        return {"status": "nonlinear_or_inconsistent", "span_seconds": str(span),
                "fit_max_residual_seconds": str(residual)}
    status = "relative_drift_candidate" if low > 0 or high < 0 else "drift_unresolved_at_sample_resolution"
    return {"status": status, "span_seconds": str(span), "slope_ppm": float(slope * 1_000_000),
            "slope_bounds_ppm": [float(low * 1_000_000), float(high * 1_000_000)],
            "fitted_change_seconds": str(slope * span), "fit_max_residual_seconds": str(residual)}


def _presentation(at: Fraction, points: tuple[Point, ...], gaps: set[int]) -> Point | None:
    index = bisect_right(points, at, key=lambda point: point.seconds) - 1
    if index >= 0 and points[index].seconds == at:
        return points[index]
    if index < 0 or index + 1 >= len(points) or index + 1 in gaps:
        return None
    return points[index]


def _pairs(matches: tuple[Match, ...], points: tuple[Point, ...], gaps: set[int], audio: Audio) -> list[dict]:
    rows = []
    for match in matches:
        event = match.visual
        displayed = _presentation(match.audio.at, points, gaps)
        rows.append({"picture": event.point.record(), "preceding_picture": event.preceding.record() if event.preceding else None,
                     "event_kind": event.kind, "audio_sample": match.audio.onset.sample,
                     "audio_seconds": str(match.audio.at), "audio_minus_picture_seconds": str(match.offset),
                     "sample_resolution_bound_seconds": str(_uncertainty(match, audio)),
                     "picture_displayed_at_audio": displayed.record() if displayed else None,
                     "displayed_frame_delta": displayed.ordinal - event.point.ordinal if displayed else None})
    return rows


def _beat_alignment(events: tuple[VisualEvent, ...], audio: Audio, onsets: tuple[SoundEvent, ...]) -> list[dict]:
    clock = "audio-relative-presentation-clock"
    updates = track_tempo(tuple(event.onset for event in onsets), audio.rate, clock=clock)
    rows: list[dict] = []
    for event in events:
        elapsed = event.at - audio.start
        index = bisect_right(updates, (elapsed * audio.rate) // 1, key=lambda item: item.available_sample) - 1
        update = updates[index] if index >= 0 else None
        grid = update.grid if update else None
        row = {"picture": event.point.record(), "status": update.status if update else "no_available_onsets"}
        if grid is None or update is None:
            rows.append(row)
            continue
        phase = beat_phase(grid, elapsed, clock=clock)
        row["status"] = phase.status
        if phase.phase is None:
            rows.append(row)
            continue
        signed = phase.phase - 1 if phase.phase >= Fraction(1, 2) else phase.phase
        rows.append({**row, "basis": grid.basis, "anchor_audio_sample": update.onset_sample,
                     "bpm": float(grid.bpm), "phase_cycles": str(signed),
                     "picture_minus_nearest_pulse_seconds": str(signed * grid.period_s)})
    return rows


def measure(audio: Audio | None, events: tuple[VisualEvent, ...], points: tuple[Point, ...],
            options: Options = Options(), *, gaps: set[int] | None = None) -> dict:
    if audio is None:
        return {"status": "audio_unavailable", "intent": "unestablished"}
    if len(events) > _EVENT_LIMIT:
        return {"status": "event_budget_exceeded", "intent": "unestablished"}
    sound = detect_audio(audio)
    if len(sound) > _EVENT_LIMIT:
        return {"status": "event_budget_exceeded", "intent": "unestablished"}
    width = max(Fraction(3, 200), min(Fraction(7, 100), median(
        (item.frame_interval for item in events)
    ) * Fraction(5, 4))) if events else Fraction(3, 200)
    common = {"intent": "unestablished", "picture_events": len(events),
              "audio_events": len(sound), "audio_stream": audio.stream, "audio_rate": audio.rate,
              "audio_start_seconds": str(audio.start), "beat_alignment": _beat_alignment(events, audio, sound),
              "audio_onsets": [{"sample": item.onset.sample, "decision_sample": item.onset.decision_sample,
                                "seconds": str(item.at)} for item in sound]}
    if len(events) < 3 or len(sound) < 3:
        return {"status": "insufficient_onset_pairs", **common}
    corr = cross_correlate(tuple(item.at for item in events), tuple(item.at for item in sound), options.max_lag, width)
    if corr is None or corr.score < .42 or corr.ambiguous or corr.at_search_boundary:
        return {"status": "ambiguous_or_unpaired_onsets", **common, "correlation": corr.record() if corr else None}
    matches = _nearest(events, sound, lambda _: corr.lag, width + _BIN)
    if len(matches) < 3:
        return {"status": "ambiguous_or_unpaired_onsets", **common, "correlation": corr.record()}
    origin, intercept, slope = _trend(matches)
    refined = _nearest(events, sound, lambda t: intercept + slope * (t - origin), width)
    if len(refined) >= len(matches):
        matches = refined
    if len(matches) * 5 < max(len(events), len(sound)) * 3:
        return {"status": "insufficient_match_coverage", **common, "correlation": corr.record()}
    offsets = tuple(match.offset for match in matches)
    return {
        "status": "timing_candidate", **common, "correlation": corr.record(), "paired_events": len(matches),
        "match_coverage": round(len(matches) / max(len(events), len(sound)), 6),
        "pairing_gate_seconds": str(width),
        "audio_minus_picture_median_seconds": str(median(offsets)),
        "offset_spread_seconds": str(max(offsets) - min(offsets)),
        "sampling_interval_bound_seconds": str(max(_uncertainty(match, audio) for match in matches)),
        "drift": _drift(matches, audio), "pairs": _pairs(matches, points, gaps or set(), audio),
    }


def analyze_sync(clip: Clip, options: Options = Options(), runtime: OpenCV | None = None) -> dict:
    events, gaps = visual_events(clip, runtime or OpenCV(), options.nominal_rate)
    result = measure(clip.audio, events, clip.points, options, gaps=gaps)
    return {
        "schema": 1, "review_status": "human_review_required", "video_stream": clip.stream,
        "clock_axis": "decoded_media_presentation", "offset_sign": "positive_means_audio_later",
        "nominal_rate": str(options.nominal_rate) if options.nominal_rate is not None else None,
        "pts_gaps": [{"before": clip.points[i - 1].record(), "after": clip.points[i].record()} for i in sorted(gaps)],
        "visual_events": [{"point": event.point.record(), "before": event.preceding.record() if event.preceding else None,
                           "kind": event.kind} for event in events],
        **result,
    }
