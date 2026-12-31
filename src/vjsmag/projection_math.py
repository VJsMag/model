"""Planar projection estimates and deterministic reference calculations."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from importlib import import_module
from itertools import combinations
from math import hypot, isfinite, sqrt
from statistics import fmean

from .lineage import text

type Number = int | float | Fraction
type XY = tuple[Number, Number]
type V2 = tuple[float, float]
type V3 = tuple[float, float, float]
type M3 = tuple[V3, V3, V3]


class GeometryError(ValueError):
    pass


def finite(value: Number) -> float:
    if type(value) is bool or not isinstance(value, (int, float, Fraction)):
        raise GeometryError("finite_bounded_coordinate_required")
    if not -(10**12) <= value <= 10**12 or not isfinite(value):
        raise GeometryError("finite_bounded_coordinate_required")
    return float(value)


def nonnegative(value: Number) -> float:
    result = finite(value)
    if result < 0:
        raise GeometryError("negative_uncertainty_or_extent")
    return result


def positive(value: Number) -> float:
    result = finite(value)
    if result <= 0:
        raise GeometryError("positive_extent_required")
    return result


def dot(a: V3, b: V3) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def cross(a: V3, b: V3) -> V3:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def add(a: V3, b: V3) -> V3:
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


def sub(a: V3, b: V3) -> V3:
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def scale(a: V3, factor: float) -> V3:
    return a[0] * factor, a[1] * factor, a[2] * factor


def transpose(matrix: M3) -> M3:
    a, b, c = matrix
    return (a[0], b[0], c[0]), (a[1], b[1], c[1]), (a[2], b[2], c[2])


def multiply(left: M3, right: M3) -> M3:
    x, y, z = transpose(right)

    def row(value: V3) -> V3:
        return dot(value, x), dot(value, y), dot(value, z)

    a, b, c = left
    return row(a), row(b), row(c)


def inverse(matrix: M3) -> M3:
    a, b, c = matrix
    rows = (cross(b, c), cross(c, a), cross(a, b))
    determinant = dot(a, rows[0])
    scale_of_terms = sum(abs(x * y) for x, y in zip(a, rows[0], strict=True))
    if abs(determinant) <= 1e-12 * scale_of_terms:
        raise GeometryError("singular_or_unstable_transform")
    x, y, z = transpose(rows)
    return scale(x, 1 / determinant), scale(y, 1 / determinant), scale(z, 1 / determinant)


class Unit(StrEnum):
    METRE = "m"
    PIXEL = "px"
    NORMALIZED = "normalized"


@dataclass(frozen=True)
class Frame2:
    name: str
    unit: Unit

    def __post_init__(self) -> None:
        text(self.name, limit=128)
        if type(self.unit) is not Unit:
            raise GeometryError("explicit_coordinate_unit_required")


@dataclass(frozen=True)
class Point2:
    frame: Frame2
    xy: XY

    def __post_init__(self) -> None:
        if type(self.frame) is not Frame2 or len(self.xy) != 2:
            raise GeometryError("point2_coordinate_frame_required")
        for value in self.xy:
            finite(value)


@dataclass(frozen=True)
class Measurement:
    nominal: float
    sigma: float
    source: str

    def __post_init__(self) -> None:
        finite(self.nominal)
        nonnegative(self.sigma)
        text(self.source, limit=256)


@dataclass(frozen=True)
class Estimate:
    value: float
    sigma: float
    unit: str
    assumptions: tuple[str, ...]
    status: str = field(default="estimated", init=False)

    def __post_init__(self) -> None:
        if not isfinite(self.value) or not isfinite(self.sigma) or self.sigma < 0 or not self.assumptions:
            raise GeometryError("finite_estimate_and_uncertainty_required")


@dataclass(frozen=True)
class Raster:
    width: int
    height: int
    pixel_aspect: Fraction

    def __post_init__(self) -> None:
        if (type(self.width) is not int or type(self.height) is not int or min(self.width, self.height) < 1
                or max(self.width, self.height) > 100_000 or type(self.pixel_aspect) is not Fraction
                or not Fraction(1, 16) <= self.pixel_aspect <= 16):
            raise GeometryError("invalid_raster_or_pixel_aspect")

    @property
    def display_aspect(self) -> Fraction:
        return Fraction(self.width, self.height) * self.pixel_aspect

    def contains(self, point: XY) -> bool:
        return 0 <= point[0] < self.width and 0 <= point[1] < self.height


@dataclass(frozen=True)
class ThrowPlan:
    width: Estimate
    height: Estimate
    density_x: Estimate
    density_y: Estimate
    display_aspect: Fraction


def measured_throw_ratio(distance_m: Measurement, width_m: Measurement) -> Estimate:
    d, w = positive(distance_m.nominal), positive(width_m.nominal)
    value = d / w
    sigma = hypot(distance_m.sigma / w, value * width_m.sigma / w)
    return Estimate(value, sigma, "m/m", (
        "Axial distance and active image width on a fronto-parallel plane.",
        "Independent distance and width standard uncertainties, propagated to first order.",
        distance_m.source, width_m.source,
    ))


def throw_plan(distance_m: Measurement, ratio: Measurement, raster: Raster) -> ThrowPlan:
    d, r = positive(distance_m.nominal), positive(ratio.nominal)
    width = positive(d / r)
    sigma = hypot(distance_m.sigma / r, width * ratio.sigma / r)
    aspect = float(raster.display_aspect)
    height = positive(width / aspect)
    assumptions = (
        "Rectified fronto-parallel image with full active raster and fixed zoom.",
        "Independent distance and throw-ratio standard uncertainties. Pixel aspect is treated as exact.",
        distance_m.source, ratio.source,
    )
    return ThrowPlan(Estimate(width, sigma, "m", assumptions), Estimate(height, sigma / aspect, "m", assumptions),
                     Estimate(raster.width / width, raster.width / width * sigma / width, "px/m", assumptions),
                     Estimate(raster.height / height, raster.height / height * sigma / width, "px/m", assumptions),
                     raster.display_aspect)


@dataclass(frozen=True)
class Control:
    source: Point2
    target: Point2
    source_sigma: V2
    target_sigma: V2

    def __post_init__(self) -> None:
        if len(self.source_sigma) != 2 or len(self.target_sigma) != 2:
            raise GeometryError("control_point_uncertainty_required")
        for value in (*self.source_sigma, *self.target_sigma):
            nonnegative(value)


@dataclass(frozen=True)
class PlanarAssumptions:
    surface_id: str
    plane_reference: str
    image_model: str

    def __post_init__(self) -> None:
        for value in (self.surface_id, self.plane_reference, self.image_model):
            text(value, limit=256)


@dataclass(frozen=True)
class Homography:
    source: Frame2
    target: Frame2
    matrix: M3
    assumptions: PlanarAssumptions
    solver: str
    training: tuple[Control, ...]
    normalized_condition: float | None = None

    def __post_init__(self) -> None:
        if type(self.assumptions) is not PlanarAssumptions:
            raise GeometryError("documented_planar_assumptions_required")
        if self.source == self.target or len(self.matrix) != 3 or any(len(row) != 3 for row in self.matrix):
            raise GeometryError("invalid_planar_transform")
        for row in self.matrix:
            for value in row:
                finite(value)
        inverse(self.matrix)

    def _value(self, point: Point2) -> tuple[V2, float]:
        if point.frame != self.source:
            raise GeometryError("homography_coordinate_frame_mismatch")
        p = (finite(point.xy[0]), finite(point.xy[1]), 1.0)
        x, y, w = (dot(row, p) for row in self.matrix)
        if abs(w) <= 1e-12 * sum(abs(a * b) for a, b in zip(self.matrix[2], p, strict=True)):
            raise GeometryError("point_on_projective_horizon")
        return (x / w, y / w), w

    def forward(self, point: Point2) -> Point2:
        value, _ = self._value(point)
        return Point2(self.target, value)

    def backward(self, point: Point2) -> Point2:
        reversal = Homography(self.target, self.source, _scaled_matrix(inverse(self.matrix)), self.assumptions, self.solver, ())
        return reversal.forward(point)

    def jacobian(self, point: Point2) -> tuple[V2, V2]:
        (u, v), w = self._value(point)
        a, b, c = self.matrix
        return ((a[0] - u * c[0]) / w, (a[1] - u * c[1]) / w), ((b[0] - v * c[0]) / w, (b[1] - v * c[1]) / w)


def _controls(controls: tuple[Control, ...], *, four: bool) -> tuple[Frame2, Frame2]:
    if not 4 <= len(controls) <= 256 or four and len(controls) != 4:
        raise GeometryError("exactly_four_controls_required" if four else "invalid_control_count")
    source, target = controls[0].source.frame, controls[0].target.frame
    if source == target or any(item.source.frame != source or item.target.frame != target for item in controls):
        raise GeometryError("mixed_control_coordinate_frames")
    for coordinates in (tuple(item.source.xy for item in controls), tuple(item.target.xy for item in controls)):
        group = tuple((finite(x), finite(y)) for x, y in coordinates)
        spread = max(max(p[i] for p in group) - min(p[i] for p in group) for i in (0, 1))
        if not spread or any(hypot(a[0] - b[0], a[1] - b[1]) <= 1e-10 * spread for a, b in combinations(group, 2)):
            raise GeometryError("duplicate_or_unresolved_controls")
        if len(group) == 4 and any(
            abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) <= 1e-10 * spread**2
            for a, b, c in combinations(group, 3)
        ):
            raise GeometryError("collinear_or_unstable_controls")
    return source, target


def _matrix(rows: Iterable[Iterable[Number]]) -> M3:
    translated = tuple(tuple(float(value) for value in row) for row in rows)
    a, b, c = translated
    return (a[0], a[1], a[2]), (b[0], b[1], b[2]), (c[0], c[1], c[2])


def _scaled_matrix(raw: M3) -> M3:
    coefficient = max((value for row in raw for value in row), key=abs)
    if not coefficient:
        raise GeometryError("empty_planar_transform")
    a, b, c = raw
    return scale(a, 1 / coefficient), scale(b, 1 / coefficient), scale(c, 1 / coefficient)


def _fit_result(
    controls: tuple[Control, ...], source: Frame2, target: Frame2, raw: M3, plane: PlanarAssumptions,
    solver: str, condition: float | None = None,
) -> Homography:
    result = Homography(source, target, _scaled_matrix(raw), plane, solver, controls, condition)
    signs = {result._value(pair.source)[1] > 0 for pair in controls}
    if len(signs) != 1:
        raise GeometryError("projective_horizon_crosses_calibration_region")
    return result


def fit_reference(controls: tuple[Control, ...], plane: PlanarAssumptions) -> Homography:
    """Reference solution using exact decimal-to-Fraction row reduction."""
    source, target = _controls(controls, four=True)
    zero, one = Fraction(0), Fraction(1)
    rows: list[list[Fraction]] = []
    for item in controls:
        x, y = (Fraction(str(v)) for v in item.source.xy)
        u, v = (Fraction(str(v)) for v in item.target.xy)
        rows.extend(([x, y, one, zero, zero, zero, -u * x, -u * y, -u],
                     [zero, zero, zero, x, y, one, -v * x, -v * y, -v]))
    pivots: list[int] = []
    for column in range(9):
        slot = len(pivots)
        candidate = next((index for index in range(slot, 8) if rows[index][column]), None)
        if candidate is None:
            continue
        rows[slot], rows[candidate] = rows[candidate], rows[slot]
        pivot = rows[slot][column]
        rows[slot] = [entry / pivot for entry in rows[slot]]
        for index, row in enumerate(rows):
            if index != slot and row[column]:
                factor = row[column]
                rows[index] = [value - factor * other for value, other in zip(row, rows[slot], strict=True)]
        pivots.append(column)
    if len(pivots) != 8:
        raise GeometryError("rank_deficient_controls")
    free = next(index for index in range(9) if index not in pivots)
    coeffs = [zero] * 9
    coeffs[free] = one
    for row_index, column in enumerate(pivots):
        coeffs[column] = -rows[row_index][free]
    major = max(map(abs, coeffs))
    divided = [float(value / major) for value in coeffs]
    return _fit_result(controls, source, target, _matrix((divided[:3], divided[3:6], divided[6:])), plane, "exact_four_point")


def fit_numpy(controls: tuple[Control, ...], plane: PlanarAssumptions) -> Homography:
    """Hartley-normalized DLT using NumPy SVD. Reports fit conditioning."""
    source, target = _controls(controls, four=False)
    try:
        np = import_module("numpy")
    except ModuleNotFoundError as exc:
        if exc.name != "numpy":
            raise
        raise RuntimeError("optional_numpy_backend_unavailable") from None

    def normalize(points: tuple[XY, ...]):
        coordinates = np.asarray(points, dtype=np.float64)
        center = coordinates.mean(axis=0)
        centered = coordinates - center
        spread = np.linalg.norm(centered, axis=1).mean()
        if not spread:
            raise GeometryError("duplicate_or_unresolved_controls")
        factor = sqrt(2) / spread
        return centered * factor, _matrix(((factor, 0, -factor * center[0]), (0, factor, -factor * center[1]), (0, 0, 1)))

    left, a = normalize(tuple(pair.source.xy for pair in controls))
    right, b = normalize(tuple(pair.target.xy for pair in controls))
    rows: list[tuple[float, ...]] = []
    for (x, y), (u, v) in zip(left, right, strict=True):
        rows.extend(((x, y, 1, 0, 0, 0, -u * x, -u * y, -u), (0, 0, 0, x, y, 1, -v * x, -v * y, -v)))
    try:
        _, singular, vectors = np.linalg.svd(rows, full_matrices=len(rows) < 9)
    except np.linalg.LinAlgError:
        raise GeometryError("planar_svd_failed") from None
    if singular[7] <= singular[0] * 1e-10:
        raise GeometryError("rank_deficient_controls")
    condition = float(singular[0] / singular[7])
    raw = multiply(multiply(inverse(b), _matrix(vectors[-1].reshape(3, 3))), a)
    return _fit_result(controls, source, target, raw, plane, "numpy_normalized_dlt", condition)


@dataclass(frozen=True)
class Alignment:
    count: int
    rms: float
    maximum: float
    conditional_pick_rms: float
    unit: Unit
    basis: str
    status: str = field(default="estimated", init=False)


def planar_alignment(transform: Homography, holdout: tuple[Control, ...]) -> Alignment:
    """Reprojection on controls independent of the fit, with propagated pick noise."""
    if not holdout or len(holdout) > 256:
        raise GeometryError("independent_holdout_required")
    trained_source = {item.source for item in transform.training}
    trained_target = {item.target for item in transform.training}
    if (len({item.source for item in holdout}) != len(holdout) or len({item.target for item in holdout}) != len(holdout)
            or any(item.source in trained_source or item.target in trained_target for item in holdout)):
        raise GeometryError("holdout_overlaps_or_repeats_fit")
    errors = []
    picks = []
    for item in holdout:
        predicted = transform.forward(item.source)
        if item.target.frame != transform.target:
            raise GeometryError("holdout_coordinate_frame_mismatch")
        errors.append(hypot(predicted.xy[0] - item.target.xy[0], predicted.xy[1] - item.target.xy[1]))
        sx, sy = item.source_sigma
        px, py = item.target_sigma
        (a, b), (c, d) = transform.jacobian(item.source)
        picks.append((a * sx)**2 + (b * sy)**2 + (c * sx)**2 + (d * sy)**2 + px**2 + py**2)
    return Alignment(len(errors), sqrt(fmean(value**2 for value in errors)), max(errors), sqrt(fmean(picks)),
                     transform.target.unit, "independent_holdout_conditional_on_fitted_matrix")
