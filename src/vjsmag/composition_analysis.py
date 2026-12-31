"""Convert exact raster measurements into bounded descriptions and review hypotheses."""

from dataclasses import asdict, dataclass
from enum import StrEnum
from operator import ge, le
from collections.abc import Callable
from typing import Protocol

from .composition_features import Features, compare, measure
from .composition_types import Context, Frame, MAX_FRAMES, MAX_SEQUENCE_PIXELS, PROFILE, Raster


class Level(StrEnum):
    OBSERVATION = "measured_description"
    INTERPRETATION = "interpretation_requires_human_review"
    MODEL_CANDIDATE = "model_candidate_requires_human_review"


@dataclass(frozen=True)
class Finding:
    cue: str
    dimension: str
    level: Level
    text: str
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class Rule:
    finding: Finding
    checks: tuple[tuple[str, Callable[[float, float], bool], float], ...]

    def matches(self, values: dict[str, float]) -> bool:
        return all(name in values and compare_value(values[name], limit) for name, compare_value, limit in self.checks)


def _rule(cue: str, dimension: str, description: str, *checks: tuple[str, Callable[[float, float], bool], float],
          interpretation: bool = False) -> Rule:
    level = Level.INTERPRETATION if interpretation else Level.OBSERVATION
    return Rule(Finding(cue, dimension, level, description, tuple(dict.fromkeys(row[0] for row in checks))), checks)


_RULES = (
    _rule("broad_luminance_contrast", "contrast", "The sampled 5th to 95th percentile luminance range is broad.",
          ("luminance_p05_p95", ge, .50)),
    _rule("narrow_luminance_contrast", "contrast", "Most sampled luminance falls within a narrow range.",
          ("luminance_p05_p95", le, .12)),
    _rule("left_weighted_activity", "balance", "The left half contains most of the measured contrast and edge activity.",
          ("left_activity", ge, .65), ("centroid_x", le, .45)),
    _rule("right_weighted_activity", "balance", "The right half contains most of the measured contrast and edge activity.",
          ("right_activity", ge, .65), ("centroid_x", ge, .55)),
    _rule("upper_weighted_activity", "balance", "The upper half contains most of the measured contrast and edge activity.",
          ("upper_activity", ge, .65), ("centroid_y", le, .45)),
    _rule("lower_weighted_activity", "balance", "The lower half contains most of the measured contrast and edge activity.",
          ("lower_activity", ge, .65), ("centroid_y", ge, .55)),
    _rule("centered_activity", "balance", "The weighted center of raster activity is near the frame center.",
          ("centroid_x", ge, .43), ("centroid_x", le, .57), ("centroid_y", ge, .43), ("centroid_y", le, .57)),
    _rule("left_right_agreement", "symmetry", "The sampled color pattern closely agrees under left–right reflection.",
          ("left_right_mirror_error", le, .025), ("centroid_x", ge, .45), ("centroid_x", le, .55),
          ("edge_share", ge, .015)),
    _rule("top_bottom_agreement", "symmetry", "The sampled color pattern closely agrees under top–bottom reflection.",
          ("top_bottom_mirror_error", le, .025), ("centroid_y", ge, .45), ("centroid_y", le, .55),
          ("edge_share", ge, .015)),
    _rule("left_right_difference", "asymmetry", "The left–right reflection differs substantially from the original sample.",
          ("left_right_mirror_error", ge, .15)),
    _rule("top_bottom_difference", "asymmetry", "The top–bottom reflection differs substantially from the original sample.",
          ("top_bottom_mirror_error", ge, .15)),
    _rule("horizontal_repetition", "rhythm", "A repeated period appears along the horizontal luminance or edge profile.",
          ("x_repeat", ge, .65), ("x_period", ge, 0.)),
    _rule("vertical_repetition", "rhythm", "A repeated period appears along the vertical luminance or edge profile.",
          ("y_repeat", ge, .65), ("y_period", ge, 0.)),
    _rule("dense_transitions", "texture", "Color transitions occupy a large share of the sampled positions.",
          ("edge_share", ge, .45), ("edge_mean", ge, .12)),
    _rule("chroma_separation", "color_relationships", "Two common saturated hue groups are widely separated in HSV hue.",
          ("dominant_hue_share", ge, .15), ("secondary_hue_share", ge, .15), ("hue_separation", ge, 120.)),
    _rule("nearby_hues", "color_relationships", "Two common saturated hue groups occupy nearby HSV hue bins.",
          ("dominant_hue_share", ge, .15), ("secondary_hue_share", ge, .15), ("hue_separation", le, 60.)),
    _rule("border_space", "negative_space", "The connected, quiet border region could read as negative space around the active forms.",
          ("border_quiet_share", ge, .55), ("edge_share", ge, .015), interpretation=True),
    _rule("tile_emphasis", "visual_hierarchy", "The most active tile could draw emphasis because it concentrates contrast and edges.",
          ("peak_tile_share", ge, .45), ("edge_share", ge, .015), interpretation=True),
    _rule("nested_layering", "depth", "The shared center-out tone bands could read as layering in this framing.",
          ("shared_radial_bands", ge, 3.), interpretation=True),
    _rule("geometric_reading", "abstraction", "The regular axial edges could invite a geometric reading of the composition.",
          ("axial_edge_share", ge, .80), ("edge_share", ge, .035), interpretation=True),
)
CUE_PROTOCOL = tuple(rule.finding for rule in _RULES)


class Vision(Protocol):
    """Trusted local adapter. Its output remains untrusted candidate data."""

    def suggest(self, sample: Raster, frame_digest: str, cues: tuple[Finding, ...]) -> object: ...


@dataclass(frozen=True)
class VisionResult:
    status: str
    suggestions: tuple[Finding, ...] = ()
    rejected: int = 0


def _vision_findings(raw: object, digest: str, allowed: dict[str, Finding]) -> VisionResult:
    if (type(raw) is not dict or set(raw) != {"frame_sha256", "suggestions"} or raw["frame_sha256"] != digest
            or type(raw["suggestions"]) is not list or len(raw["suggestions"]) > 12):
        return VisionResult("model_response_rejected")
    candidates: dict[str, Finding] = {}
    rejected = 0
    for item in raw["suggestions"]:
        if type(item) is not dict or set(item) != {"cue", "evidence"} or type(item["cue"]) is not str:
            rejected += 1
            continue
        description = allowed.get(item["cue"])
        evidence = item["evidence"]
        if (description is None or description.cue in candidates or type(evidence) is not list
                or len(evidence) != len(description.evidence) or any(type(id) is not str for id in evidence)
                or set(evidence) != set(description.evidence)):
            rejected += 1
            continue
        candidates[description.cue] = Finding(description.cue, description.dimension, Level.MODEL_CANDIDATE,
                                              description.text, description.evidence)
    return VisionResult("awaiting_human_review" if candidates or not rejected else "model_response_rejected",
                        tuple(candidates[key] for key in sorted(candidates)), rejected)


def _describe(features: Features) -> tuple[Finding, ...]:
    values = {item.id: float(item.value) for item in features.metrics if isinstance(item.value, (int, float))}
    return tuple(rule.finding for rule in _RULES if rule.matches(values))


def _validate_frames(frames: tuple[Frame, ...]) -> None:
    if not 1 <= len(frames) <= MAX_FRAMES or sum(
        item.raster.width * item.raster.height for item in frames
    ) > MAX_SEQUENCE_PIXELS:
        raise ValueError("composition_sequence_limit")
    for previous, current in zip(frames, frames[1:]):
        a, b = previous.point, current.point
        if (a is None or b is None or a.stream != b.stream or a.time_base != b.time_base
                or a.ordinal >= b.ordinal or a.pts >= b.pts
                or (previous.raster.width, previous.raster.height) != (current.raster.width, current.raster.height)):
            raise ValueError("invalid_composition_sequence")


def analyze(frames: tuple[Frame, ...], context: Context, *, vision: Vision | None = None,
            authorize: Callable[[], None] | None = None) -> dict:
    """The host gates input and delivery; a model adapter also requires a live authorization callback."""
    if type(context) is not Context or (vision is not None and authorize is None):
        raise ValueError("composition_context_or_vision_gate_required")
    _validate_frames(frames)
    previous_features = None
    previous_frame = None
    entries = []
    transitions = []
    for frame in frames:
        if authorize:
            authorize()
        features = measure(frame.raster)
        descriptions = _describe(features)
        interpretations = {item.cue: item for item in descriptions if item.level is Level.INTERPRETATION}
        result = VisionResult("NOT EXECUTED")
        digest = frame.raster.digest
        if vision is not None and authorize is not None:
            authorize()
            try:
                raw = vision.suggest(features.sampled, digest, CUE_PROTOCOL)
                result = _vision_findings(raw, digest, {item.cue: item for item in descriptions})
            except PermissionError:
                raise
            except (OSError, ValueError, RecursionError):
                result = VisionResult("model_unavailable_or_invalid")
            authorize()
        entries.append({
            "frame_sha256": digest, "point": frame.point.record() if frame.point else None,
            "size": [frame.raster.width, frame.raster.height],
            "sample_size": [features.sampled.width, features.sampled.height],
            "metrics": [asdict(metric) for metric in features.metrics],
            "observations": [asdict(item) for item in descriptions if item.level is Level.OBSERVATION],
            "interpretations": [asdict(item) for item in interpretations.values()],
            "vision": asdict(result),
        })
        if previous_frame and previous_frame.point and frame.point and previous_features:
            metrics = compare(previous_features, features)
            changed = metrics[1].value
            assert isinstance(changed, (int, float))
            text = ("A substantial share of sample positions crossed the RGB change threshold." if changed >= .15 else
                    "Few sample positions crossed the RGB change threshold." if changed <= .02 else
                    "Some sample positions crossed the RGB change threshold.")
            transitions.append({
                "from": previous_frame.point.record(), "to": frame.point.record(),
                "from_frame_sha256": entries[-2]["frame_sha256"], "to_frame_sha256": digest,
                "interval_seconds": str(frame.point.seconds - previous_frame.point.seconds),
                "metrics": [asdict(metric) for metric in metrics],
                "observation": asdict(Finding("sampled_change", "movement", Level.OBSERVATION, text, ("changed_area",))),
            })
        previous_features, previous_frame = features, frame
    return {
        "schema": 1, "profile": PROFILE, "context": context, "frames": entries, "transitions": transitions,
        "temporal_status": "sample_comparison" if transitions else "single_frame_motion_unobserved",
        "review_status": "human_review_required",
    }


def rubric() -> tuple[dict[str, str], ...]:
    return (
        {"criterion": "visible_support", "pass": "Each description points to the right frame, metric or bounded region.",
         "fail": "A description asserts a feature absent from the sample or uses a mismatched reference."},
        {"criterion": "scope", "pass": "Color and temporal claims use the declared display representation and sample times.",
         "fail": "The review infers staging, camera motion, display calibration or actual geometry from pixels alone."},
        {"criterion": "interpretation", "pass": "Readings are qualified, grounded and allow plausible alternatives.",
         "fail": "Aesthetic merit, intent, genre, authorship or historical influence is presented as a measured result."},
        {"criterion": "privacy", "pass": "The description concerns composition without identifying or profiling people.",
         "fail": "The review attempts identification, sensitive inference or unrelated image reuse."},
    )
