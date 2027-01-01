"""Programmatically generated AV motion fixtures and their known reference outcomes."""

from array import array
import argparse
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import random
from statistics import median
import subprocess
import sys
import tempfile

from .motion_analysis import analyze
from .motion_media import _bounded, decode
from .motion_types import Clip
from .workstation_files import private_dir

WIDTH, HEIGHT, FPS = 128, 96, 25
RATE = 8000


@dataclass(frozen=True)
class Fixture:
    name: str
    frames: tuple[bytes, ...]
    shifts: tuple[tuple[int, int], ...] = ()
    period_frames: int | None = None
    flashes: tuple[int, ...] = ()
    cuts: tuple[int, ...] = ()
    pcm: bytes | None = None
    vfr: bool = False


def _texture(seed: int, width: int = 256, height: int = 192) -> bytes:
    rng = random.Random(seed)
    field = bytes(rng.randrange(45, 205) for _ in range((width // 2 + 1) * (height // 2 + 1)))
    row_length = width // 2 + 1
    return bytes(field[y // 2 * row_length + x // 2] for y in range(height) for x in range(width))


def _translate(shifts: tuple[tuple[int, int], ...]) -> tuple[bytes, ...]:
    source = _texture(118)
    return tuple(b"".join(source[(54 - dy + y) * 256 + 65 - dx:(54 - dy + y) * 256 + 65 - dx + WIDTH]
                          for y in range(HEIGHT)) for dx, dy in shifts)


def _clicks(frames: int, events: tuple[int, ...], delay: Fraction) -> bytes:
    values = array("h", [0]) * (frames * RATE // FPS)
    for event in events:
        start = int((Fraction(event, FPS) + delay) * RATE)
        # Short bipolar test pulses, without any musical sample or speech.
        for i in range(90):
            values[start + i] = 22000 if (i // 5) % 2 == 0 else -22000
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def fixtures() -> tuple[Fixture, ...]:
    translation = tuple((2 * i, i) for i in range(25))
    acceleration = tuple((i * i // 4, 0) for i in range(16))
    phases = tuple((2 * min(i % 16, 16 - i % 16), 0) for i in range(65))
    dark = bytes(value // 3 for value in _texture(20, WIDTH, HEIGHT))
    bright = bytes(150 + value // 3 for value in _texture(21, WIDTH, HEIGHT))
    flashes = (10, 22, 34, 46)
    pulse = bytes([245]) * (WIDTH * HEIGHT)
    sync = tuple(pulse if i in flashes else dark if i < 54 else bright for i in range(60))
    source = _texture(27)
    deform = []
    for i in range(24):
        # Distinct signed translations by quadrant mimic divergent local motion.
        rows = []
        for y in range(HEIGHT):
            py = 44 + y + (i // 2 if y < HEIGHT // 2 else -i // 2)
            row = py * 256
            rows.append(source[row + 60 + i:row + 60 + i + WIDTH // 2]
                        + source[row + 60 + WIDTH // 2 - i:row + 60 + WIDTH - i])
        deform.append(b"".join(rows))
    fade_frames = tuple(bytes(round(pixel * min(1., max(0., (i - 3) / 10))) for pixel in bright) for i in range(19))
    zoom = []
    for i in range(16):
        scale = 1 + .024 * i
        zoom.append(bytes(source[round(96 + (y - HEIGHT / 2) / scale) * 256 + round(128 + (x - WIDTH / 2) / scale)]
                          for y in range(HEIGHT) for x in range(WIDTH)))
    return (
        Fixture("global_translation", _translate(translation), translation),
        Fixture("accelerating_animation", _translate(acceleration), acceleration),
        Fixture("closed_loop", _translate(phases), period_frames=16),
        Fixture("static_hold", (dark,) * 20),
        Fixture("flash_cut_sync", sync, flashes=flashes, cuts=(54,), pcm=_clicks(len(sync), flashes, Fraction(1, 20))),
        Fixture("local_deformation", tuple(deform)),
        Fixture("continuous_fade", fade_frames),
        Fixture("coherent_zoom", tuple(zoom)),
        Fixture("variable_timing", _translate(translation), vfr=True),
    )


def encode_fixture(fixture: Fixture, *, fps: Fraction = Fraction(FPS), audio_rate: int = RATE,
                   frame_times: tuple[Fraction, ...] | None = None) -> bytes:
    with tempfile.TemporaryDirectory(prefix="vjsmag-motion-") as directory:
        root = Path(directory)
        pixels = root / "frames.raw"
        pixels.write_bytes(b"".join(fixture.frames))
        argv = ["/usr/bin/ffmpeg", "-v", "error", "-nostdin", "-f", "rawvideo", "-pixel_format", "gray",
                 "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(fps), "-i", str(pixels)]
        if fixture.pcm is not None:
            audio = root / "pulses.raw"
            audio.write_bytes(fixture.pcm)
            argv.extend(("-f", "s16le", "-ar", str(audio_rate), "-ac", "1", "-i", str(audio), "-map", "0:v",
                         "-map", "1:a", "-c:a", "pcm_s16le"))
        if frame_times is not None:
            from math import lcm

            if (fixture.vfr or len(frame_times) != len(fixture.frames) or frame_times[0] != 0
                    or any(a >= b for a, b in zip(frame_times, frame_times[1:]))):
                raise ValueError("invalid_fixture_frame_times")
            denominator = lcm(*(value.denominator for value in frame_times))
            if denominator > 10**8:
                raise ValueError("fixture_timebase_too_fine")
            ticks = tuple(int(value * denominator) for value in frame_times)
            # Fit alternating intervals and encode only deviations (for example a dropped packet).
            if len(ticks) < 3:
                raise ValueError("fixture_timeline_needs_three_frames")
            first, two = ticks[1], ticks[2]
            residuals = [at - (i // 2 * two + i % 2 * first) for i, at in enumerate(ticks)]
            changes = [(i, b - a) for i, (a, b) in enumerate(zip(residuals, residuals[1:]), 1) if b != a]
            if len(changes) > 24:
                raise ValueError("fixture_timeline_expression_limit")
            correction = "".join(f"+({delta})*gte(N\\,{i})" for i, delta in changes)
            expression = f"{two}*floor(N/2)+{first}*mod(N\\,2){correction}"
            argv.extend(("-filter_threads", "1", "-vf", f"settb=1/{denominator},setpts={expression}",
                         "-enc_time_base:v", f"1:{denominator}", "-fps_mode", "passthrough"))
        elif fixture.vfr:
            argv.extend(("-filter_threads", "1", "-vf", "settb=1/1000,setpts=N*40+floor(N/2)*20",
                         "-enc_time_base", "1:1000", "-fps_mode", "passthrough"))
        argv.extend(("-map_metadata", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact", "-threads", "1",
                     "-c:v", "ffv1", "-pix_fmt", "gray", "-f", "nut", "pipe:1"))
        return _bounded(tuple(argv), b"", 8 * 1024**2)


def _compare(reference: Fixture, decoded: Clip, measured: dict) -> dict:
    timing = [point.seconds - decoded.points[0].seconds for point in decoded.points]
    expected_timing = [Fraction(40 * index + 20 * (index // 2), 1000) if reference.vfr else Fraction(index, FPS)
                       for index in range(len(reference.frames))]
    result: dict = {"exact_timing": timing == expected_timing,
                    "max_pts_error_seconds": float(max(abs(a - b) for a, b in zip(timing, expected_timing, strict=True))),
                    "exact_decoded_raster": decoded.luminance == reference.frames}
    transitions = {item["point"]["ordinal"]: item["kind"] for item in measured["transitions"]}
    expected = {**{index: "flash_candidate" for index in reference.flashes},
                **{index: "abrupt_transition_candidate" for index in reference.cuts}}
    result["expected_transitions"] = len(expected)
    result["true_positives"] = sum(transitions.get(index) == kind for index, kind in expected.items())
    result["false_positives"] = sum(expected.get(index) != kind for index, kind in transitions.items())
    result["passed"] = result["exact_timing"] and result["exact_decoded_raster"] and transitions == expected
    if reference.shifts:
        errors = []
        for trajectory in measured["trajectories"]:
            anchor = trajectory["points"][0]
            x0, y0 = reference.shifts[anchor["frame"]]
            for point in trajectory["points"][1:]:
                x1, y1 = reference.shifts[point["frame"]]
                error = ((point["x"] - anchor["x"] - (x1 - x0))**2 +
                         (point["y"] - anchor["y"] - (y1 - y0))**2)**.5
                errors.append(error)
        candidates = [row for row in measured["pairs"] if row.get("screen_motion") == "global_translation_candidate"]
        result["track_samples"] = len(errors)
        result["tracking_p50_error_px"] = round(median(errors), 4) if errors else None
        result["tracking_p95_error_px"] = round(sorted(errors)[(len(errors) * 95 - 1) // 100], 4) if errors else None
        result["global_translation_pairs"] = len(candidates)
        result["passed"] &= bool(errors) and result["tracking_p95_error_px"] < .65 and len(candidates) >= len(timing) // 2
        if reference.name == "accelerating_animation":
            acceleration = [row["acceleration_p50_px_s2"] for row in measured["pairs"]
                            if row.get("acceleration_p50_px_s2") is not None]
            shifts = reference.shifts
            expected_acc = [abs(c[0] - 2 * b[0] + a[0]) * FPS**2 for a, b, c in zip(shifts, shifts[1:], shifts[2:])]
            result["median_acceleration_error_px_s2"] = round(abs(median(acceleration) - median(expected_acc)), 3)
            result["passed"] &= result["median_acceleration_error_px_s2"] < 100
    if reference.period_frames:
        loop = measured["repetition"]
        result["period_frames"] = loop.get("period_frames")
        result["period_seconds"] = loop.get("period_seconds")
        result["passed"] &= result["period_frames"] == reference.period_frames
    if reference.name == "static_hold":
        result["held_frames"] = measured["holds"][0]["to"]["ordinal"] + 1 if measured["holds"] else 0
        result["passed"] &= result["held_frames"] == len(timing)
    if reference.pcm is not None:
        synced = measured["av_synchronization"]
        result["sync_candidates"] = len(synced.get("pairs", ()))
        offset = synced.get("audio_minus_picture_median_seconds")
        result["sync_audio_minus_picture_seconds"] = offset
        result["sync_offset_error_seconds"] = float(abs(Fraction(offset) - Fraction(1, 20))) if offset else None
        result["passed"] &= bool(offset) and result["sync_candidates"] == len(reference.flashes) and result["sync_offset_error_seconds"] < .005
    if reference.name == "local_deformation":
        result["nonuniform_pairs"] = sum(row.get("screen_motion") == "deformation_or_layered_motion_candidate"
                                         for row in measured["pairs"])
        result["passed"] &= result["nonuniform_pairs"] >= 6
    if reference.name == "continuous_fade":
        fades = measured["gradual_transitions"]
        result["gradual_transitions"] = len(fades)
        result["passed"] &= (len(fades) == 1 and fades[0]["direction"] == "brighter"
                             and fades[0]["from"]["ordinal"] == 3 and fades[0]["to"]["ordinal"] == 13)
    if reference.name == "coherent_zoom":
        scales = [row["scale_ratio"] for row in measured["pairs"]
                  if row.get("screen_motion") == "global_scale_or_rotation_candidate"]
        result["scale_candidates"] = len(scales)
        result["median_pair_scale_ratio"] = round(median(scales), 5) if scales else None
        result["passed"] &= len(scales) >= 8 and 1.012 <= result["median_pair_scale_ratio"] <= 1.032
    if reference.vfr:
        result["varied_sample_intervals"] = not measured["timing"]["regular_sampling"]
        result["passed"] &= result["varied_sample_intervals"]
    return result


def evaluate(output: Path | None = None) -> dict:
    directory = private_dir(output) if output is not None else None
    results = {}
    versions = None
    for fixture in fixtures():
        # This direct invocation only receives bytes generated by encode_fixture in this loop.
        raw = encode_fixture(fixture)
        clip = decode(raw, audio=fixture.pcm is not None, invoke=_bounded)
        report = analyze(clip)
        versions = report["backend"]
        results[fixture.name] = {**_compare(fixture, clip, report), "fixture_sha256": sha256(raw).hexdigest()}
        if directory is not None:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(directory / (fixture.name + ".nut"), flags, 0o600), "wb") as file:
                file.write(raw)
    tp = sum(row["true_positives"] for row in results.values())
    fp = sum(row["false_positives"] for row in results.values())
    expected = sum(row["expected_transitions"] for row in results.values())
    version = subprocess.run(("/usr/bin/ffmpeg", "-version"), capture_output=True, check=True, timeout=4).stdout.splitlines()[0]
    return {"schema": 1, "synthetic": True, "ffmpeg": version.decode("ascii"), "backend": versions,
            "passed": sum(row["passed"] for row in results.values()), "total": len(results),
            "transition_precision": tp / (tp + fp) if tp + fp else None,
            "transition_recall": tp / expected, "fixtures": results,
            "private_media_execution": "NOT EXECUTED"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, help="Existing private directory outside Git for generated NUT clips")
    args = parser.parse_args()
    report = evaluate(args.fixtures)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] == report["total"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
