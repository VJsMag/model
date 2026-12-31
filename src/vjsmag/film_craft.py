"""Cinematography calculations and creative design contracts for written briefs."""

from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from math import atan, degrees, log2

from .film_formats import HandoffRole
from .film_timing import frame_rate
from .lineage import RevisionKey, text
from .signal_budget import count, nonnegative, positive


@dataclass(frozen=True)
class Lens:
    focal_length_mm: Fraction
    active_width_mm: Fraction
    active_height_mm: Fraction
    horizontal_squeeze: Fraction

    def __post_init__(self) -> None:
        for name in ("focal_length_mm", "active_width_mm", "active_height_mm", "horizontal_squeeze"):
            value = positive(getattr(self, name))
            if value > 10_000:
                raise ValueError("lens_dimension_out_of_range")
            object.__setattr__(self, name, value)
        if not 1 <= self.horizontal_squeeze <= 4:
            raise ValueError("unsupported_horizontal_squeeze")


@dataclass(frozen=True)
class FieldOfView:
    horizontal_deg: float
    vertical_deg: float
    plane_width_m: Fraction
    plane_height_m: Fraction
    assumptions: tuple[str, ...] = (
        "Rectilinear pinhole approximation on a fronto-parallel plane.",
        "The supplied sensor dimensions are the active capture area.",
        "Horizontal squeeze is represented by the nominal desqueezed field. Optical distortion and breathing are excluded.",
    )


def lens_framing(lens: Lens, distance_m: int | Fraction) -> FieldOfView:
    distance = positive(distance_m)
    horizontal = lens.active_width_mm * lens.horizontal_squeeze / lens.focal_length_mm
    vertical = lens.active_height_mm / lens.focal_length_mm
    return FieldOfView(2 * degrees(atan(float(horizontal / 2))), 2 * degrees(atan(float(vertical / 2))),
                       horizontal * distance, vertical * distance)


def shutter_seconds(angle_degrees: int | Fraction, fps: int | Fraction) -> Fraction:
    angle = positive(angle_degrees)
    if angle > 360:
        raise ValueError("shutter_angle_must_not_exceed_360")
    return angle / (360 * frame_rate(fps))


@dataclass(frozen=True)
class Exposure:
    fps: Fraction
    shutter_degrees: Fraction
    f_number: Fraction
    nd_stops: Fraction
    iso_setting: int

    def __post_init__(self) -> None:
        fps = frame_rate(self.fps)
        shutter_seconds(self.shutter_degrees, fps)
        aperture, nd = positive(self.f_number), nonnegative(self.nd_stops)
        if not Fraction(1, 4) <= aperture <= 128 or nd > 30 or count(self.iso_setting) > 4_000_000:
            raise ValueError("exposure_plan_out_of_range")
        object.__setattr__(self, "fps", fps)
        object.__setattr__(self, "shutter_degrees", positive(self.shutter_degrees))
        object.__setattr__(self, "f_number", aperture)
        object.__setattr__(self, "nd_stops", nd)

    @property
    def exposure_s(self) -> Fraction:
        return shutter_seconds(self.shutter_degrees, self.fps)


@dataclass(frozen=True)
class ExposureChange:
    light_at_sensor_stops: float
    iso_setting_stops: float
    assumptions: tuple[str, ...] = (
        "Relative model at fixed scene luminance, nominal f-number and stated ND.",
        "Transmission, flicker, sensor readout, clipping and actual camera gain are excluded.",
        "ISO setting change is reported separately from estimated light at the sensor.",
    )


def _log2_ratio(value: Fraction) -> float:
    return log2(value.numerator) - log2(value.denominator)


def exposure_change(before: Exposure, after: Exposure) -> ExposureChange:
    shutter = _log2_ratio(after.exposure_s / before.exposure_s)
    aperture = -2 * _log2_ratio(after.f_number / before.f_number)
    return ExposureChange(shutter + aperture - float(after.nd_stops - before.nd_stops),
                          _log2_ratio(Fraction(after.iso_setting, before.iso_setting)))


@dataclass(frozen=True)
class Illuminance:
    lux: Fraction
    reference: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "lux", nonnegative(self.lux))
        text(self.reference, limit=256)


@dataclass(frozen=True)
class LightBalance:
    key_to_fill: Fraction
    key_plus_fill_to_fill: Fraction
    references: tuple[str, str]
    assumption: str = "Isolated readings on one plane with key and fill modeled additively."


def light_balance(key: Illuminance, fill: Illuminance) -> LightBalance:
    ratio = key.lux / positive(fill.lux)
    return LightBalance(ratio, 1 + ratio, (key.reference, fill.reference))


class ShotScale(StrEnum):
    ESTABLISHING = "establishing"
    WIDE = "wide"
    MEDIUM = "medium"
    CLOSE = "close"
    DETAIL = "detail"


class Movement(StrEnum):
    LOCKED = "locked"
    PAN_TILT = "pan_tilt"
    DOLLY = "dolly"
    HANDHELD = "handheld"
    STABILIZED = "stabilized"


class ScreenDirection(StrEnum):
    LEFT = "left"
    RIGHT = "right"
    STATIC = "static"


class AxisSide(StrEnum):
    A = "side_a"
    B = "side_b"


@dataclass(frozen=True)
class ArtNote:
    intent: str
    tradeoff: str
    basis: str = field(default="creative_judgment_on_written_brief", init=False)

    def __post_init__(self) -> None:
        text(self.intent, limit=512)
        text(self.tradeoff, limit=512)


@dataclass(frozen=True)
class ShotPlan:
    id: str
    scale: ShotScale
    movement: Movement
    framing: str
    lens: Lens
    exposure: Exposure
    lighting: str
    approach: ArtNote
    action_axis: str | None = None
    axis_side: AxisSide | None = None
    screen_direction: ScreenDirection | None = None

    def __post_init__(self) -> None:
        for value in (self.id, self.framing, self.lighting):
            text(value, limit=512)
        if self.action_axis is not None:
            text(self.action_axis, limit=128)
        if type(self.scale) is not ShotScale or type(self.movement) is not Movement:
            raise ValueError("invalid_shot_plan")
        if self.axis_side is not None and (type(self.axis_side) is not AxisSide or self.action_axis is None):
            raise ValueError("axis_side_requires_declared_action_axis")
        if self.screen_direction is not None and type(self.screen_direction) is not ScreenDirection:
            raise ValueError("invalid_screen_direction")


class CutIntent(StrEnum):
    CONTINUITY = "continuity"
    MONTAGE = "montage"
    DELIBERATE_DISCONTINUITY = "deliberate_discontinuity"


@dataclass(frozen=True)
class CutCheck:
    intent: CutIntent
    status: str
    warnings: tuple[str, ...]


def check_cut(outgoing: ShotPlan, incoming: ShotPlan, intent: CutIntent) -> CutCheck:
    """Check declared shot-plan continuity when that is the chosen artistic intent."""
    if type(intent) is not CutIntent:
        raise ValueError("explicit_cut_intent_required")
    if intent is not CutIntent.CONTINUITY:
        return CutCheck(intent, "creative_choice", ())
    if (outgoing.action_axis is None or outgoing.action_axis != incoming.action_axis or outgoing.axis_side is None
            or incoming.axis_side is None or outgoing.screen_direction is None or incoming.screen_direction is None):
        return CutCheck(intent, "insufficient_declared_coverage", ())
    warnings = []
    if outgoing.axis_side is not incoming.axis_side:
        warnings.append("crosses_declared_action_axis")
    if {outgoing.screen_direction, incoming.screen_direction} == {ScreenDirection.LEFT, ScreenDirection.RIGHT}:
        warnings.append("reverses_declared_screen_direction")
    return CutCheck(intent, "review_cut_continuity" if warnings else "consistent_with_declared_plan", tuple(warnings))


class Stage(StrEnum):
    EDIT = "edit_and_montage"
    KEY = "chroma_key"
    VFX = "compositing_and_vfx"
    GRAPHICS = "motion_graphics"
    GRADE = "colour_and_finishing"
    SOUND = "audio_post"
    LIVE = "live_show_playback"


@dataclass(frozen=True)
class PostStep:
    stage: Stage
    deliverable: HandoffRole
    creative: ArtNote
    verification: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.stage) is not Stage or type(self.deliverable) is not HandoffRole or not 1 <= len(self.verification) <= 16:
            raise ValueError("post_step_requires_declared_handoff_checks")
        for item in self.verification:
            text(item, limit=512)


@dataclass(frozen=True)
class ProductionBrief:
    revision: RevisionKey
    purpose: str
    shots: tuple[ShotPlan, ...]
    steps: tuple[PostStep, ...]
    target: RevisionKey
    basis: str = field(default="synthetic_written_brief", init=False)

    def __post_init__(self) -> None:
        if type(self.revision) is not RevisionKey or type(self.target) is not RevisionKey:
            raise ValueError("revisioned_brief_and_target_required")
        text(self.purpose, limit=512)
        if (not 1 <= len(self.shots) <= 64 or not 1 <= len(self.steps) <= 32
                or len({shot.id for shot in self.shots}) != len(self.shots)):
            raise ValueError("invalid_brief_shots_or_steps")


class Topic(StrEnum):
    COMPOSITION = "cinematography_composition"
    LENS = "lens_and_framing"
    EXPOSURE = "exposure_shutter_and_frame_rate"
    LIGHT = "lighting"
    MOVEMENT = "camera_movement"
    EDIT = "editing_and_montage"
    CONTINUITY = "continuity"
    KEY = "chroma_key"
    COMPOSITE = "compositing_and_vfx"
    GRAPHICS = "motion_graphics"
    LIVE = "cinema_to_live_show"


@dataclass(frozen=True)
class Practice:
    topic: Topic
    creative_question: str
    technical_check: str


PRACTICES = (
    Practice(Topic.COMPOSITION, "Where should attention move within the shot, and when should it leave the frame?",
             "Record display aspect, crop and safe regions for the intended screens."),
    Practice(Topic.LENS, "Choose camera position for perspective, then choose focal length for framing.",
             "Compare active sensor area and working distance, and test focus breathing if it matters."),
    Practice(Topic.EXPOSURE, "How much motion blur serves the pace and texture of this sequence?",
             "Calculate exposure time from shutter angle and rate. Check flicker and clipping on the intended capture."),
    Practice(Topic.LIGHT, "How should the light separate foreground, surfaces and moving performers?",
             "Keep key, fill and combined readings distinct and compare from the same reference plane."),
    Practice(Topic.MOVEMENT, "What changes in the framing or spatial relationship as the camera moves?",
             "Define movement endpoints and match arrival times to repeatable cues."),
    Practice(Topic.EDIT, "Should the cut connect a visible action, repeat a motif or create an intentional jump?",
             "Mark the frame ranges and preserve editorial handles before sending a plate."),
    Practice(Topic.CONTINUITY, "Should the viewer retain or deliberately lose their sense of position?",
             "Compare declared action axis, eyelines, screen direction and match-action points."),
    Practice(Topic.KEY, "Which edges and semi-transparent elements should the composite retain?",
             "Keep clean plates and compare matte detail, spill and edge transitions over known backgrounds."),
    Practice(Topic.COMPOSITE, "How should foreground and background share light, depth cues and motion?",
             "Check sequence numbering, working colour, alpha convention and plate handles before compositing."),
    Practice(Topic.GRAPHICS, "What must remain legible across movement, duration and viewing distance?",
             "Check type at destination scale, frame blends and the safe region for each output."),
    Practice(Topic.LIVE, "Which moment should carry across from the cinema edit when cues can change mid-piece?",
             "Document playback decode, audio routing, looping points, fallback and timed venue tests."),
)
