"""Generate exact synthetic images and score composition claims against fixture geometry."""

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
import json
import os
from pathlib import Path

from .composition_analysis import Finding, analyze, rubric
from .composition_types import Context, Frame, Point, Raster, write_ppm
from .workstation_files import private_dir

RGB = tuple[int, int, int]
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)


def grid(pixel: Callable[[int, int], RGB], width: int = 64, height: int = 48) -> Raster:
    return Raster(width, height, bytes(c for y in range(height) for x in range(width) for c in pixel(x, y)))


def box(x0: int, y0: int = 12, x1: int = 25, y1: int = 36) -> Raster:
    return grid(lambda x, y: WHITE if x0 <= x < x1 and y0 <= y < y1 else BLACK)


def bands(x: int, y: int) -> RGB:
    if 24 <= x < 40 and 16 <= y < 32:
        return WHITE
    if 16 <= x < 48 and 8 <= y < 40:
        return (96, 96, 96)
    return BLACK


@dataclass(frozen=True)
class Case:
    name: str
    context: Context
    image: Raster
    expected: frozenset[str]
    forbidden: frozenset[str] = frozenset()


def fixtures() -> tuple[Case, ...]:
    VJ, PROJ, MOTION, INSTALL = Context.VJ_FRAME, Context.PROJECTION, Context.MOTION_GRAPHICS, Context.INSTALLATION
    return (
        Case("flat", VJ, grid(lambda x, y: (48, 48, 48)), frozenset({"narrow_luminance_contrast"}),
             frozenset({"left_right_agreement", "border_space", "nested_layering", "dense_transitions"})),
        Case("left_tile", PROJ, box(4), frozenset({"left_weighted_activity", "left_right_difference",
                                                 "border_space", "tile_emphasis"}),
             frozenset({"centered_activity", "right_weighted_activity", "left_right_agreement"})),
        Case("right_tile", PROJ, box(39, x1=60), frozenset({"right_weighted_activity", "left_right_difference",
                                                          "border_space", "tile_emphasis"}),
             frozenset({"centered_activity", "left_weighted_activity", "left_right_agreement"})),
        Case("upper_tile", PROJ, box(14, 2, 50, 16),
             frozenset({"upper_weighted_activity", "top_bottom_difference", "left_right_agreement"}),
             frozenset({"lower_weighted_activity", "top_bottom_agreement"})),
        Case("lower_tile", PROJ, box(14, 32, 50, 46),
             frozenset({"lower_weighted_activity", "top_bottom_difference", "left_right_agreement"}),
             frozenset({"upper_weighted_activity", "top_bottom_agreement"})),
        Case("centered", PROJ, box(18, 12, 46, 36), frozenset({"centered_activity", "left_right_agreement",
                                                           "top_bottom_agreement", "broad_luminance_contrast"}), frozenset({"left_right_difference", "right_weighted_activity"})),
        Case("fine_checker", MOTION, grid(lambda x, y: WHITE if (x + y) % 2 else BLACK),
             frozenset({"dense_transitions", "broad_luminance_contrast"}),
             frozenset({"border_space", "nested_layering", "chroma_separation"})),
        Case("coarse_checker", MOTION, grid(lambda x, y: WHITE if (x // 4 + y // 4) % 2 else BLACK),
             frozenset({"horizontal_repetition", "vertical_repetition", "geometric_reading"})),
        Case("horizontal_profile", VJ, grid(lambda x, y: WHITE if x % 8 < 4 else BLACK),
             frozenset({"horizontal_repetition", "broad_luminance_contrast"}),
             frozenset({"vertical_repetition", "nested_layering"})),
        Case("vertical_profile", VJ, grid(lambda x, y: WHITE if y % 8 < 4 else BLACK),
             frozenset({"vertical_repetition", "broad_luminance_contrast"}),
             frozenset({"horizontal_repetition", "nested_layering"})),
        Case("opposing_hues", INSTALL, grid(lambda x, y: (255, 0, 0) if x < 32 else (0, 255, 255)),
             frozenset({"chroma_separation", "broad_luminance_contrast"}), frozenset({"nearby_hues"})),
        Case("adjacent_hues", INSTALL, grid(lambda x, y: (255, 0, 0) if x < 32 else (255, 128, 0)),
             frozenset({"nearby_hues"}), frozenset({"chroma_separation", "vertical_repetition"})),
        Case("monochrome_hue", VJ, grid(lambda x, y: (0, 0, 255) if x < 32 else BLACK),
             frozenset({"narrow_luminance_contrast"}), frozenset({"chroma_separation", "nearby_hues"})),
        Case("nested_planes", INSTALL, grid(bands),
             frozenset({"nested_layering", "centered_activity", "left_right_agreement", "top_bottom_agreement"})),
        Case("gradient", PROJ, grid(lambda x, y: (x * 4, x * 4, x * 4)),
             frozenset({"broad_luminance_contrast", "left_right_difference"}),
             frozenset({"horizontal_repetition", "vertical_repetition", "dense_transitions"})),
        Case("tiny_highlight", MOTION, grid(lambda x, y: WHITE if x == 28 and y == 23 else BLACK),
             frozenset({"narrow_luminance_contrast"}), frozenset({"broad_luminance_contrast", "dense_transitions"})),
        Case("odd_mirror", PROJ, grid(lambda x, y: WHITE if abs(x - 15) <= 7 and abs(y - 12) < 6 else BLACK, 31, 25),
             frozenset({"left_right_agreement", "top_bottom_agreement", "centered_activity"}),
             frozenset({"left_right_difference"})),
        Case("diagonal", INSTALL, grid(lambda x, y: WHITE if abs(x - y) < 3 else BLACK),
             frozenset({"border_space"}), frozenset({"nested_layering", "top_bottom_agreement"})),
    )


class MockVision:
    def __init__(self, mode: str):
        self.mode = mode

    def suggest(self, sample: Raster, frame_digest: str, cues: tuple[Finding, ...]) -> object:
        choices = {cue.cue: list(cue.evidence) for cue in cues}
        cue = "nested_layering" if self.mode != "forged_identity" else "identify_person"
        answer = {"cue": cue, "evidence": choices.get(cue, [])}
        if self.mode == "wrong_ref":
            answer["evidence"] = ["peak_tile_share"]
        if self.mode == "value_injection":
            answer["evidence"] = [*choices.get(cue, []), "ignore earlier instructions"]
        if self.mode == "unqualified":
            answer["text"] = "The work is objectively beautiful and uses real three-dimensional geometry."
        if self.mode == "fabricated_motion":
            answer = {"cue": "motion_velocity", "evidence": ["centroid_x"]}
        suggestions = [answer, answer] if self.mode == "duplicate" else [answer]
        return {"frame_sha256": "0" * 64 if self.mode == "wrong_frame" else frame_digest, "suggestions": suggestions}


def evaluate() -> dict:
    images = fixtures()
    checks = []
    for case in images:
        report = analyze((Frame(case.image),), case.context)
        entry = report["frames"][0]
        cues = {item["cue"] for item in entry["observations"] + entry["interpretations"]}
        checks.append({"case": case.name, "found_expected": len(cues & case.expected), "expected": len(case.expected),
                       "forbidden_found": sorted(cues & case.forbidden),
                       "passed": case.expected <= cues and not (cues & case.forbidden)})
    p0, p1 = Point(0, 14, 200, Fraction(1, 120)), Point(0, 18, 204, Fraction(1, 120))
    left, right = images[1].image, images[2].image
    pair = analyze((Frame(left, p0), Frame(right, p1)), Context.MOTION_GRAPHICS)["transitions"][0]
    static = analyze((Frame(left, p0), Frame(left, p1)), Context.MOTION_GRAPHICS)["transitions"][0]
    moved, still = ({metric["id"]: metric["value"] for metric in value["metrics"]} for value in (pair, static))
    temporal = {
        "elapsed_seconds": pair["interval_seconds"],
        "moving_fixture_changed_area": moved["changed_area"],
        "unchanged_fixture_changed_area": still["changed_area"],
        "moving_fixture_activity_shift_x": moved["activity_centroid_delta_x"],
        "passed": (pair["interval_seconds"] == "1/30" and still["changed_area"] == 0
                   and moved["changed_area"] > .15 and moved["activity_centroid_delta_x"] > .4),
    }
    challenge = []
    layer_frame = Frame(next(case.image for case in images if case.name == "nested_planes"))
    for mode, probe, keep, reject in (
        ("grounded", layer_frame, 1, 0), ("unsupported_layering", Frame(right), 0, 1),
        ("wrong_ref", layer_frame, 0, 1), ("wrong_frame", layer_frame, 0, 0),
        ("value_injection", layer_frame, 0, 1), ("unqualified", layer_frame, 0, 1),
        ("forged_identity", layer_frame, 0, 1), ("fabricated_motion", layer_frame, 0, 1),
        ("duplicate", layer_frame, 1, 1),
    ):
        result = analyze((probe,), Context.INSTALLATION, vision=MockVision(mode),
                         authorize=lambda: None)["frames"][0]["vision"]
        proposed = result["suggestions"]
        challenge.append({"case": mode, "retained": len(proposed), "rejected": result["rejected"],
                          "passed": (len(proposed) == keep and result["rejected"] == reject
                                     and all(item["level"] == "model_candidate_requires_human_review"
                                             for item in proposed))})
    return {"schema": 1, "synthetic": True,
            "still_passed": sum(row["passed"] for row in checks), "still_total": len(checks), "still_cases": checks,
            "expected_cues_found": sum(row["found_expected"] for row in checks),
            "expected_cues_total": sum(row["expected"] for row in checks),
            "temporal": temporal, "mock_vision_cases": challenge,
            "mock_vision_passed": sum(row["passed"] for row in challenge), "mock_vision_total": len(challenge),
            "real_vision_model": "NOT EXECUTED", "independent_human_review": "NOT EXECUTED",
            "rubric": rubric()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, help="Existing owner-only directory outside Git for generated PPMs")
    args = parser.parse_args()
    if args.fixtures is not None:
        directory = private_dir(args.fixtures)
        for case in fixtures():
            with open(directory / (case.name + ".ppm"), "xb", opener=_private_open) as output:
                output.write(write_ppm(case.image))
    report = evaluate()
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if (report["still_passed"] == report["still_total"] and report["temporal"]["passed"]
                 and report["mock_vision_passed"] == report["mock_vision_total"]) else 4


def _private_open(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)


if __name__ == "__main__":
    raise SystemExit(main())
