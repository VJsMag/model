"""Shot boundaries, sampled recurrence and candidate audiovisual timing."""

from fractions import Fraction
from statistics import median
from typing import Any

from .motion_flow import OpenCV
from .motion_types import Audio, Point


def difference(runtime: OpenCV, a: Any, b: Any) -> float:
    return float(runtime.np.mean(runtime.cv.absdiff(a, b))) / 255


def transitions(runtime: OpenCV, frames: tuple[Any, ...], gaps: set[int]) -> tuple[dict[int, str], set[int]]:
    np = runtime.np
    counts = [np.bincount(image.ravel() // 16, minlength=16) / image.size for image in frames]
    changes = {i for i in range(1, len(frames)) if i not in gaps
               and difference(runtime, frames[i - 1], frames[i]) >= .18
               and float(np.sum(np.abs(counts[i - 1] - counts[i]))) / 2 >= .36}
    events = {}
    interrupted = set(changes)
    for i in sorted(changes):
        if i in events:
            continue
        if (i + 1 in changes and difference(runtime, frames[i - 1], frames[i + 1]) <= .035):
            events[i] = "flash_candidate"
            events[i + 1] = "flash_return"
        else:
            events[i] = "abrupt_transition_candidate"
    return events, interrupted


def fades(frames: tuple[Any, ...], points: tuple[Point, ...], excluded: set[int]) -> list[dict]:
    means = [float(frame.mean()) / 255 for frame in frames]
    runs: list[list[int]] = []
    for i, (start, end) in enumerate(zip(means, means[1:]), 1):
        delta = end - start
        sign = 1 if delta >= .012 else -1 if delta <= -.012 else 0
        if not sign or not .012 <= abs(delta) <= .13 or i in excluded:
            continue
        if runs and runs[-1][1] == i - 1 and runs[-1][2] == sign:
            runs[-1][1] = i
        else:
            runs.append([i - 1, i, sign])
    return [{"kind": "gradual_luminance_transition_candidate", "from": points[a].record(), "to": points[b].record(),
             "change": round(means[b] - means[a], 6), "direction": "brighter" if sign == 1 else "darker"}
            for a, b, sign in runs if b - a >= 4 and abs(means[b] - means[a]) >= .24]


def recurrence(runtime: OpenCV, frames: tuple[Any, ...], points: tuple[Point, ...],
               regular: bool, interrupted: bool) -> dict:
    if not regular or interrupted or len(frames) < 12:
        return {"status": "insufficient_regular_continuous_samples"}
    np, cv = runtime.np, runtime.cv
    images = np.stack([cv.resize(frame, (24, 24), interpolation=cv.INTER_AREA) for frame in frames]).astype(np.float32)
    if float(np.mean(np.std(images, axis=0))) / 255 < .012:
        return {"status": "insufficient_temporal_variation"}
    max_lag = len(frames) // 3
    costs = [float(np.mean(np.abs(images[lag:] - images[:-lag]))) / 255 for lag in range(1, max_lag + 2)]
    peaks = [(lag, costs[lag - 1]) for lag in range(3, max_lag + 1) if costs[lag - 1] <= .025
             and costs[lag - 1] + .003 < min(costs[lag - 2], costs[lag])]
    if not peaks:
        return {"status": "no_stable_recurrence"}
    score = min(value for _, value in peaks)
    lag = min(lag for lag, value in peaks if value <= score + .002)
    duration = median(b.seconds - a.seconds for a, b in zip(points, points[lag:]))
    return {"status": "visual_loop_candidate", "period_frames": lag, "period_seconds": str(duration),
            "compared_pairs": len(frames) - lag, "mean_gray_difference": round(costs[lag - 1], 6)}


def rhythm(times: tuple[Fraction, ...], basis: str) -> dict:
    if len(times) < 3:
        return {"status": "insufficient_repeated_events", "basis": basis}
    intervals = tuple(b - a for a, b in zip(times, times[1:]))
    typical = median(intervals)
    if typical <= 0 or max(abs(value - typical) for value in intervals) > typical / 5:
        return {"status": "irregular_sampled_events", "basis": basis, "events": len(times)}
    return {"status": "regular_visual_event_candidate", "basis": basis, "events": len(times),
            "median_interval_seconds": str(typical)}


def sync_candidates(audio: Audio | None, visual: tuple[Point, ...], step: Fraction) -> dict:
    # Keep the older point-only API for callers without the entire presentation table.
    from .av_sync import Options, VisualEvent, measure

    events = tuple(VisualEvent(point, None, "provided_event", step) for point in visual)
    return measure(audio, events, (), Options(max_lag=Fraction(9, 50)))
