"""Generate exact timing controls and evaluate native FFmpeg A/V synchronization."""

from array import array
from bisect import bisect_right
import argparse
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

from .av_sync import Options, analyze_sync
from .motion_benchmark import HEIGHT, WIDTH, Fixture, encode_fixture
from .motion_flow import OpenCV
from .motion_media import _bounded, decode
from .workstation_files import private_dir


@dataclass(frozen=True)
class Case:
    name: str
    fps: Fraction
    rate: int
    times: tuple[Fraction, ...]
    intended_events: tuple[int, ...]
    observed_frames: tuple[int, ...]
    offset: Fraction
    drift: Fraction = Fraction(0)
    audio_silent: bool = False
    picture_static: bool = False
    expected_status: str = "timing_candidate"
    varied_clock: bool = False


def fixtures() -> tuple[Case, ...]:
    wide = (12, 25, 43, 61, 83, 98, 126, 150, 180, 210)
    fps_ntsc = Fraction(30000, 1001)
    fps_film = Fraction(24000, 1001)
    fps_pal = Fraction(25)
    ntsc = tuple(n / fps_ntsc for n in range(225))
    film = tuple(n / fps_film for n in range(224))
    pal = tuple(n / fps_pal for n in range(222))
    tempo = (12, 26, 40, 54, 68, 82, 94, 104, 114, 124, 134, 144, 154, 164, 174, 184, 194)
    regular = tuple(range(16, 186, 13))
    varying = tuple(Fraction(n, 25) - Fraction(n % 2, 200) for n in range(222))
    keep = tuple(n for n in range(len(varying)) if n not in (83, 84))
    return (
        Case("synchronized_ntsc", fps_ntsc, 48000, ntsc, wide, tuple(range(len(ntsc))), Fraction(0)),
        Case("audio_leads_44100", fps_film, 44100, film, wide, tuple(range(len(film))), -Fraction(7, 100)),
        Case("audio_delayed_8000", fps_pal, 8000, pal, wide, tuple(range(len(pal))), Fraction(1, 8)),
        Case("tempo_change", fps_pal, 48000, pal, tempo, tuple(range(len(pal))), Fraction(3, 100)),
        Case("vfr_missing_picture_event", fps_pal, 8000, varying, wide, keep, Fraction(2, 25), varied_clock=True),
        Case("relative_clock_drift", fps_film, 48000, film, wide, tuple(range(len(film))),
             Fraction(3, 100), drift=Fraction(3, 250)),
        Case("silent_audio", fps_pal, 48000, pal, wide, tuple(range(len(pal))), Fraction(0), audio_silent=True,
             expected_status="insufficient_onset_pairs"),
        Case("unchanging_picture", fps_pal, 8000, pal, wide, tuple(range(len(pal))), Fraction(0), picture_static=True,
             expected_status="insufficient_onset_pairs"),
        Case("periodic_alias", fps_pal, 8000, pal, regular, tuple(range(len(pal))), Fraction(1, 20),
             expected_status="ambiguous_or_unpaired_onsets"),
    )


def markers(case: Case) -> dict[int, int]:
    if case.audio_silent:
        return {}
    first = case.times[case.intended_events[0]]
    return {i: round((case.times[i] + case.offset + case.drift * (case.times[i] - first)) * case.rate)
            for i in case.intended_events}


def _encode(case: Case, expected: dict[int, int]) -> bytes:
    dark = bytes([27]) * (WIDTH * HEIGHT)
    bright = bytes([230]) * (WIDTH * HEIGHT)
    visible = set(case.intended_events) if not case.picture_static else set()
    frames = tuple(bright if n in visible else dark for n in case.observed_frames)
    samples = array("h", [0]) * round((case.times[-1] + Fraction(1, 8)) * case.rate)
    for position in expected.values():
        for i in range(round(case.rate * .012)):
            samples[position + i] = 22000 if (i // 5) % 2 == 0 else -22000
    if sys.byteorder != "little":
        samples.byteswap()
    times = tuple(case.times[index] for index in case.observed_frames) if case.varied_clock else None
    return encode_fixture(Fixture(case.name, frames, pcm=samples.tobytes()), fps=case.fps,
                          audio_rate=case.rate, frame_times=times)


def _expected_frame_delta(case: Case, clock: tuple[Fraction, ...], picture: int, audio_sample: int) -> int | None:
    at = Fraction(audio_sample, case.rate)
    shown = bisect_right(clock, at) - 1
    if shown < 0:
        return None
    if at == clock[shown]:
        return shown - picture
    if shown + 1 == len(clock) or case.observed_frames[shown + 1] - case.observed_frames[shown] > 1:
        return None
    return shown - picture


def evaluate(output: Path | None = None) -> dict:
    directory = private_dir(output) if output is not None else None
    runtime = OpenCV()
    rows = {}
    for case in fixtures():
        expected_audio = markers(case)
        raw = _encode(case, expected_audio)
        # Native processes here receive generated fixture bytes only.
        clip = decode(raw, audio=True, invoke=_bounded)
        clock = tuple(case.times[index] for index in case.observed_frames)
        report = analyze_sync(clip, Options(nominal_rate=None if case.varied_clock else case.fps), runtime)
        expected_visual = set() if case.picture_static else set(case.intended_events) & set(case.observed_frames)
        observed_visual = {case.observed_frames[event["point"]["ordinal"]] for event in report["visual_events"]}
        audio_events = [event["sample"] for event in report.get("audio_onsets", ())]
        audio_errors = [min(abs(expected - measured) for measured in audio_events)
                        for expected in expected_audio.values()] if audio_events else []
        expected_pairs = len(expected_visual & set(expected_audio)) if case.expected_status == "timing_candidate" else 0
        pairs = report.get("pairs", ())
        pair_errors = [abs(pair["audio_sample"] - expected_audio[case.observed_frames[pair["picture"]["ordinal"]]])
                       for pair in pairs if case.observed_frames[pair["picture"]["ordinal"]] in expected_audio]
        frame_matches = sum(
            pair["displayed_frame_delta"] == _expected_frame_delta(
                case, clock, pair["picture"]["ordinal"], expected_audio[case.observed_frames[pair["picture"]["ordinal"]]]
            )
            for pair in pairs if case.observed_frames[pair["picture"]["ordinal"]] in expected_audio
        )
        successful = (report["status"] == case.expected_status and expected_visual == observed_visual
                      and len(audio_events) == len(expected_audio) and all(error <= 2 for error in audio_errors)
                      and len(pairs) == expected_pairs and len(pair_errors) == len(pairs) and frame_matches == len(pairs)
                      and all(error <= 2 for error in pair_errors)
                      and tuple(point.seconds for point in clip.points) == clock)
        row: dict = {"status": report["status"], "audio_rate": case.rate, "presented_timestamps_exact": tuple(
            point.seconds for point in clip.points) == clock,
                     "visual_expected": len(expected_visual), "visual_found": len(expected_visual & observed_visual),
                     "visual_false_positives": len(observed_visual - expected_visual),
                     "audio_expected": len(expected_audio), "audio_detected": len(audio_events),
                     "max_audio_onset_error_samples": max(audio_errors, default=0), "matched_events": len(pairs),
                     "expected_matches": expected_pairs, "correct_displayed_frame_mappings": frame_matches,
                     "max_pair_error_samples": max(pair_errors, default=0),
                     "pts_gaps": len(report["pts_gaps"]), "fixture_sha256": sha256(raw).hexdigest(),
                     "offset_candidate_seconds": report.get("audio_minus_picture_median_seconds")}
        if case.drift:
            dr = report.get("drift", {})
            ppm = dr.get("slope_ppm")
            row["drift_status"] = dr.get("status")
            row["drift_error_ppm"] = round(abs(ppm - float(case.drift * 1_000_000)), 3) if ppm is not None else None
            successful &= (row["drift_status"] == "relative_drift_candidate"
                           and row["drift_error_ppm"] is not None and row["drift_error_ppm"] < 100)
        if case.name == "tempo_change":
            bpms = {round(event["bpm"], 2) for event in report["beat_alignment"] if "bpm" in event}
            row["observed_tempo_candidates_bpm"] = sorted(bpms)
            successful &= {107.14, 150.0} <= bpms
        if case.varied_clock:
            successful &= row["pts_gaps"] == 1
        row["passed"] = successful
        rows[case.name] = row
        if directory is not None:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(directory / (case.name + ".nut"), flags, 0o600), "wb") as file:
                file.write(raw)
    ffmpeg = subprocess.run(("/usr/bin/ffmpeg", "-version"), capture_output=True, check=True, timeout=4).stdout.splitlines()[0]
    found = sum(row["visual_found"] for row in rows.values())
    false = sum(row["visual_false_positives"] for row in rows.values())
    expected = sum(row["visual_expected"] for row in rows.values())
    return {"schema": 1, "synthetic": True, "ffmpeg": ffmpeg.decode("ascii"), "backend": runtime.versions,
            "passed": sum(row["passed"] for row in rows.values()), "total": len(rows),
            "visual_event_precision": found / (found + false), "visual_event_recall": found / expected,
            "fixtures": rows, "private_media_execution": "NOT EXECUTED"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, help="Existing owner-only directory outside Git for generated NUT clips")
    args = parser.parse_args()
    report = evaluate(args.fixtures)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] == report["total"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
