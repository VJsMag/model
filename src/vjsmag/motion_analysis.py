"""Preserve motion measurements and attach qualified editorial readings."""

from dataclasses import asdict
from fractions import Fraction
from math import hypot
from statistics import median

from .av_sync import Options, VisualEvent, measure, presentation_cadence
from .motion_flow import MAX_ACTIVE, MAX_TRACKS, OpenCV, TrackPoint, screen_direction
from .motion_temporal import difference, fades, recurrence, rhythm, transitions
from .motion_types import Clip


def _rounded(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


def _accelerations(trajectories: dict[int, list[TrackPoint]], point_times: tuple[Fraction, ...],
                   tracked: dict[int, tuple[float, float]], index: int) -> list[float]:
    outcome = []
    for key, (x, y) in tracked.items():
        history = trajectories[key]
        if len(history) < 2:
            continue
        a, b = history[-2:]
        dt0, dt1 = float(point_times[b.frame] - point_times[a.frame]), float(point_times[index] - point_times[b.frame])
        outcome.append(hypot((x - b.x) / dt1 - (b.x - a.x) / dt0, (y - b.y) / dt1 - (b.y - a.y) / dt0)
                       / ((dt0 + dt1) / 2))
    return outcome


def _notes(report: dict) -> list[dict]:
    readings = []
    if report["repetition"]["status"] == "visual_loop_candidate":
        readings.append({"basis": "repetition", "reading": "The sampled recurrence could act as a motif in a live set."})
    if report["rhythm"]["status"] == "regular_visual_event_candidate":
        readings.append({"basis": "rhythm", "reading": "Regular sampled changes could provide visual punctuation."})
    if report["av_synchronization"]["status"] == "timing_candidate":
        readings.append({"basis": "av_synchronization",
                         "reading": "Compare the sampled visual accents with the audio onsets during playback before "
                                    "treating the observed offset as an intentional relation."})
    for pair in report["pairs"]:
        target = pair["to"]["ordinal"]
        if pair.get("screen_motion") in {"global_translation_candidate", "global_scale_or_rotation_candidate"} and not any(
            row["basis"] == "global_translation" for row in readings
        ):
            readings.append({"basis": "global_translation", "frame": target,
                             "reading": "Coherent screen motion could guide attention. Review the shot to distinguish "
                                        "camera movement from translation within the artwork."})
        if pair.get("screen_motion") == "deformation_or_layered_motion_candidate" and not any(
            row["basis"] == "local_deformation" for row in readings
        ):
            readings.append({"basis": "local_deformation", "frame": target,
                             "reading": "Uneven local motion could draw attention to a changing form. Review the "
                                        "layers for a morph, independent movement or parallax."})
        if (pair.get("acceleration_p50_px_s2") or 0.) > 100 and not any(
            row["basis"] == "tracked_acceleration" for row in readings
        ):
            readings.append({"basis": "tracked_acceleration", "frame": target,
                             "reading": "A change in screen velocity could accent the timing of a reveal or cue."})
    return readings


def analyze(clip: Clip, runtime: OpenCV | None = None, *, sync_options: Options = Options()) -> dict:
    runtime = runtime or OpenCV()
    images = tuple(runtime.image(raw, clip.width, clip.height) for raw in clip.luminance)
    times = tuple(point.seconds for point in clip.points)
    intervals = tuple(b - a for a, b in zip(times, times[1:]))
    step = median(intervals)
    gaps = {i for i, dt in enumerate(intervals, 1) if dt > min(Fraction(1, 4), 3 * step)}
    regular = max(abs(dt - step) for dt in intervals) <= max(step / 10, clip.points[0].time_base)
    events, interrupted = transitions(runtime, images, gaps)
    tracks: dict[int, list[TrackPoint]] = {}
    active: dict[int, tuple[float, float]] = {}
    pair_rows = []
    intensities: list[float | None] = []
    holds = []
    hold_start = None

    def seed(frame: int) -> None:
        # Keep a bounded active set, while permitting new trajectories after breaks.
        for x, y in runtime.features(images[frame], tuple(active.values()), MAX_ACTIVE - len(active)):
            if len(tracks) >= MAX_FRAMES_TRACKS:
                break
            key = len(tracks)
            tracks[key] = [TrackPoint(frame, x, y)]
            active[key] = (x, y)

    seed(0)
    for i, dt in enumerate(intervals, 1):
        a, b = images[i - 1], images[i]
        change = difference(runtime, a, b)
        pair = {"from": clip.points[i - 1].record(), "to": clip.points[i].record(),
                "interval_seconds": str(dt), "mean_gray_change": _rounded(change)}
        if i in gaps or i in interrupted:
            if hold_start is not None:
                holds.append((hold_start, i - 1))
                hold_start = None
            active.clear()
            pair_rows.append({**pair, "status": events.get(i, "sampling_gap")})
            intensities.append(None)
            seed(i)
            continue
        if change <= .004:
            if hold_start is None:
                hold_start = i - 1
        elif hold_start is not None:
            holds.append((hold_start, i - 1))
            hold_start = None
        flow = runtime.flow(a, b, active, float(dt))
        acceleration = _accelerations(tracks, times, flow.points, i)
        for key, (x, y) in flow.points.items():
            tracks[key].append(TrackPoint(i, x, y))
        dx, dy = flow.translation_dx, flow.translation_dy
        motion = "no_global_motion_verdict"
        direction = None
        if (flow.scale_ratio is not None and abs(flow.scale_ratio - 1) >= .012
                or flow.rotation_degrees is not None and abs(flow.rotation_degrees) >= 1.):
            motion = "global_scale_or_rotation_candidate"
        elif dx is not None and dy is not None and hypot(dx, dy) >= .35:
            motion = "global_translation_candidate"
            direction = screen_direction(dx, dy)
        elif flow.residual_p75_px is not None and flow.residual_p75_px > 1.25:
            motion = "deformation_or_layered_motion_candidate"
        pair_rows.append({**pair, "status": "compared", "tracked_features": len(flow.points),
                          "flow_p50_px_s": _rounded(flow.flow_p50_px_s),
                          "intensity_p90_px_s": _rounded(flow.intensity_p90_px_s),
                          "active_texture_fraction": _rounded(flow.active_fraction),
                          "dominant_direction": flow.dominant_direction,
                          "direction_agreement": _rounded(flow.direction_agreement),
                          "translation_dx_px": _rounded(flow.translation_dx),
                          "translation_dy_px": _rounded(flow.translation_dy),
                          "translation_direction": direction,
                          "translation_support": _rounded(flow.translation_support), "occupied_tiles_of_16": flow.occupied_tiles,
                          "translation_residual_p75_px": _rounded(flow.residual_p75_px),
                          "scale_ratio": _rounded(flow.scale_ratio), "rotation_degrees_clockwise": _rounded(flow.rotation_degrees),
                          "similarity_support": _rounded(flow.similarity_support),
                          "similarity_residual_p85_px": _rounded(flow.similarity_residual_p85_px), "screen_motion": motion,
                          "acceleration_p50_px_s2": _rounded(median(acceleration)) if acceleration else None})
        intensities.append(flow.intensity_p90_px_s)
        active = flow.points
        if len(active) < MAX_TRACKS // 4:
            seed(i)
    if hold_start is not None:
        holds.append((hold_start, len(images) - 1))

    visual = tuple(clip.points[i] for i, status in events.items() if status != "flash_return")
    peak_times: list[Fraction] = []
    for i, (left, speed, right) in enumerate(zip(intensities, intensities[1:], intensities[2:]), 1):
        if (speed is not None and left is not None and right is not None
                and speed > max(left, right) + 2 and (not peak_times or times[i + 1] - peak_times[-1] >= Fraction(4, 25))):
            peak_times.append(times[i + 1])
    _, sync_gaps = presentation_cadence(clip.points, sync_options.nominal_rate)
    report = {
        "schema": 1, "review_status": "human_review_required", "backend": runtime.versions, "video_stream": clip.stream,
        "original_size": [clip.original_width, clip.original_height], "processed_size": [clip.width, clip.height],
        "coordinate_units": "processed pixels, +x right, +y down, unrotated decoded raster",
        "timing": {"frames": len(images), "first": clip.points[0].record(), "last": clip.points[-1].record(),
                   "min_step_seconds": str(min(intervals)), "median_step_seconds": str(step),
                   "max_step_seconds": str(max(intervals)), "regular_sampling": regular, "gaps": len(gaps)},
        "pairs": pair_rows, "transitions": [{"point": clip.points[i].record(), "kind": status}
                                           for i, status in sorted(events.items()) if status != "flash_return"],
        "gradual_transitions": fades(images, clip.points, interrupted | gaps),
        "trajectories": [{"track": key, "points": [asdict(point) for point in track]}
                         for key, track in tracks.items() if len(track) >= 2],
        "holds": [{"from": clip.points[a].record(), "to": clip.points[b].record(),
                   "seconds": str(times[b] - times[a])} for a, b in holds],
        "repetition": recurrence(runtime, images, clip.points, regular, bool(interrupted or gaps)),
        "rhythm": rhythm(tuple(point.seconds for point in visual), "visual_transitions") if len(visual) >= 3
        else rhythm(tuple(peak_times), "motion_intensity_peaks"),
        "av_synchronization": measure(clip.audio, tuple(
            VisualEvent(clip.points[i], clip.points[i - 1], kind, intervals[i - 1])
            for i, kind in sorted(events.items()) if kind != "flash_return" and i not in sync_gaps
        ), clip.points, sync_options, gaps=sync_gaps),
    }
    report["interpretations"] = _notes(report)
    return report


# A bounded number of new anonymous texture trajectories across a complete clip.
MAX_FRAMES_TRACKS = 192
