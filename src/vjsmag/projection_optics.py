"""Versioned optical declarations and bounded, rectified throw calculations."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
import re

from .lineage import RevisionKey, text
from .projection_math import GeometryError, Number, Raster, finite
from .signals import Reference


@dataclass(frozen=True)
class Bounds:
    """Minimum, nominal and maximum under a caller-declared interval model."""

    low: float
    nominal: float
    high: float

    def __post_init__(self) -> None:
        for value in (self.low, self.nominal, self.high):
            finite(value)
        if not self.low <= self.nominal <= self.high:
            raise GeometryError("unordered_optical_bounds")
        object.__setattr__(self, "low", float(self.low))
        object.__setattr__(self, "nominal", float(self.nominal))
        object.__setattr__(self, "high", float(self.high))

    @classmethod
    def exact(cls, value: Number) -> "Bounds":
        x = finite(value)
        return cls(x, x, x)

    def within(self, minimum: float = 0., maximum: float = 1e12, *, positive: bool = False) -> "Bounds":
        if self.low < minimum or self.high > maximum or (positive and self.low <= 0):
            raise GeometryError("optical_quantity_out_of_range")
        return self

    def times(self, other: "Bounds") -> "Bounds":
        self.within()
        other.within()
        return Bounds(self.low * other.low, self.nominal * other.nominal, self.high * other.high)

    def over(self, other: "Bounds") -> "Bounds":
        self.within()
        other.within(positive=True)
        return Bounds(self.low / other.high, self.nominal / other.nominal, self.high / other.low)

    def plus(self, other: "Bounds") -> "Bounds":
        return Bounds(self.low + other.low, self.nominal + other.nominal, self.high + other.high)


class EvidenceBasis(StrEnum):
    DOCUMENTED = "caller_documented"
    MEASURED = "caller_reported_measurement"
    SYNTHETIC = "synthetic_assumption"


@dataclass(frozen=True)
class OpticalEvidence:
    reference: Reference
    date: date
    basis: EvidenceBasis
    method: str
    snapshot_sha256: str | None = None

    def __post_init__(self) -> None:
        if type(self.reference) is not Reference or type(self.date) is not date or type(self.basis) is not EvidenceBasis:
            raise GeometryError("invalid_optical_evidence")
        text(self.method, limit=256)
        if self.snapshot_sha256 is not None:
            if type(self.snapshot_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", self.snapshot_sha256) is None:
                raise GeometryError("invalid_optical_snapshot_digest")
        elif self.basis is not EvidenceBasis.SYNTHETIC:
            raise GeometryError("optical_snapshot_digest_required")


def evidence_required(value: OpticalEvidence) -> None:
    if type(value) is not OpticalEvidence:
        raise GeometryError("versioned_optical_evidence_required")


class Technology(StrEnum):
    LCD_3 = "three_panel_lcd"
    DLP_1 = "single_chip_dlp"
    DLP_3 = "three_chip_dlp"
    LCOS = "lcos"


class Illumination(StrEnum):
    LAMP = "lamp"
    LED = "led"
    LASER_PHOSPHOR = "laser_phosphor"
    RGB_LASER = "rgb_laser"


@dataclass(frozen=True)
class ProjectorMode:
    projector: RevisionKey
    technology: Technology
    illumination: Illumination
    mode: str
    lens: RevisionKey
    evidence: OpticalEvidence

    def __post_init__(self) -> None:
        if (type(self.projector) is not RevisionKey or type(self.lens) is not RevisionKey
                or type(self.technology) is not Technology or type(self.illumination) is not Illumination):
            raise GeometryError("invalid_projector_mode")
        text(self.mode, limit=128)
        evidence_required(self.evidence)


class LensGeometry(StrEnum):
    RECTIFIED = "rectified_fronto_parallel"
    FOLDED = "folded_or_manufacturer_specific_geometry"


@dataclass(frozen=True)
class LensSpecification:
    key: RevisionKey
    projectors: tuple[RevisionKey, ...]
    geometry: LensGeometry
    distance_reference: str
    throw_min: float
    throw_max: float
    focus_min_m: float | None
    focus_max_m: float | None
    evidence: OpticalEvidence
    shift_x: Bounds | None = None
    shift_y: Bounds | None = None
    shift_convention: str | None = None
    limitations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (type(self.key) is not RevisionKey or type(self.geometry) is not LensGeometry or
                type(self.projectors) is not tuple or not 1 <= len(self.projectors) <= 64
                or any(type(item) is not RevisionKey for item in self.projectors)
                or len(set(self.projectors)) != len(self.projectors)):
            raise GeometryError("invalid_lens_identity")
        text(self.distance_reference, limit=256)
        if not 0 < finite(self.throw_min) <= finite(self.throw_max):
            raise GeometryError("invalid_lens_throw_range")
        if (self.focus_min_m is None) != (self.focus_max_m is None):
            raise GeometryError("complete_lens_focus_range_required")
        if self.focus_min_m is not None and self.focus_max_m is not None and not 0 < finite(self.focus_min_m) <= finite(self.focus_max_m):
            raise GeometryError("invalid_lens_focus_range")
        if self.shift_x is not None or self.shift_y is not None:
            if self.shift_convention is None:
                raise GeometryError("lens_shift_convention_required")
            text(self.shift_convention, limit=256)
        elif self.shift_convention is not None:
            raise GeometryError("shift_range_required_for_convention")
        for value in (self.shift_x, self.shift_y):
            if value is not None:
                value.within(-4., 4.)
        if type(self.limitations) is not tuple or len(self.limitations) > 16:
            raise GeometryError("lens_limitations_out_of_range")
        for limitation in self.limitations:
            text(limitation, limit=256)
        evidence_required(self.evidence)


@dataclass(frozen=True)
class ImageDimensions:
    width_m: Bounds
    height_m: Bounds
    active_area_m2: Bounds
    assumptions: tuple[str, ...] = (
        "Rectified full active image on a fronto-parallel plane. The declared raster fixes display aspect.",
        "Distance is axial from the specified lens reference. Interval endpoints are scenario bounds.",
        "Width and height share a common uncertain scale. Area follows width squared divided by aspect.",
    )


def distance_for_width(width_m: Bounds, throw_ratio_m_per_m: Bounds) -> Bounds:
    return width_m.within(positive=True).times(throw_ratio_m_per_m.within(positive=True))


def ratio_for_width(distance_m: Bounds, width_m: Bounds) -> Bounds:
    return distance_m.within(positive=True).over(width_m)


def dimensions_at_throw(distance_m: Bounds, throw_ratio_m_per_m: Bounds, raster: Raster) -> ImageDimensions:
    width = distance_m.within(positive=True).over(throw_ratio_m_per_m)
    aspect = Bounds.exact(raster.display_aspect)
    return ImageDimensions(width, width.over(aspect), width.times(width).over(aspect))


class Fit(StrEnum):
    WITHIN = "within_declared_range"
    OVERLAPS = "uncertainty_crosses_declared_limit"
    OUTSIDE = "outside_declared_range"
    UNKNOWN = "insufficient_applicable_declaration"


def _fit(pick: Bounds, low: float, high: float) -> Fit:
    if pick.high < low or pick.low > high:
        return Fit.OUTSIDE
    if low <= pick.low and pick.high <= high:
        return Fit.WITHIN
    return Fit.OVERLAPS


@dataclass(frozen=True)
class LensFit:
    lens: RevisionKey
    projector: RevisionKey
    throw_ratio_m_per_m: Bounds | None
    throw: Fit
    focus: Fit
    evidence: OpticalEvidence
    reason: str


def assess_lens(mode: ProjectorMode, lens: LensSpecification, distance_m: Bounds, width_m: Bounds) -> LensFit:
    expected = mode.lens == lens.key and mode.projector in lens.projectors
    if not expected or lens.geometry is not LensGeometry.RECTIFIED:
        reason = "exact_projector_or_lens_revision_mismatch" if not expected else "manufacturer_specific_geometry_required"
        return LensFit(lens.key, mode.projector, None, Fit.UNKNOWN, Fit.UNKNOWN, lens.evidence, reason)
    ratio = ratio_for_width(distance_m, width_m)
    focus = _fit(distance_m, lens.focus_min_m, lens.focus_max_m) if (
        lens.focus_min_m is not None and lens.focus_max_m is not None
    ) else Fit.UNKNOWN
    return LensFit(lens.key, mode.projector, ratio, _fit(ratio, lens.throw_min, lens.throw_max),
                   focus, lens.evidence, "uncoupled_declared_throw_and_focus_ranges")
