"""Rectified optics, surface transforms and estimated warp/blend coverage."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from math import atan2, copysign, cos, hypot, pi, sin, sqrt
from statistics import fmean
from typing import Protocol

from .lineage import text
from .projection_math import (
    Alignment, Estimate, Frame2, GeometryError, M3, Measurement, Point2, Raster, Unit, V2, V3, XY,
    add, cross, dot, finite, multiply, nonnegative, positive, scale, sub, transpose,
)

IDENTITY: M3 = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
EPS = 1e-8


def _vec(value: V3) -> None:
    if len(value) != 3:
        raise GeometryError("three_dimensional_coordinates_required")
    for item in value:
        finite(item)


def _unit(a: V3) -> V3:
    length = sqrt(dot(a, a))
    if length <= EPS:
        raise GeometryError("undefined_ray_direction")
    return scale(a, 1 / length)


@dataclass(frozen=True)
class Rigid:
    """Map named metric frames by target = rotation * source + translation."""

    source: str
    target: str
    rotation: M3
    translation_m: V3

    def __post_init__(self) -> None:
        text(self.source, limit=128)
        text(self.target, limit=128)
        if self.source == self.target or len(self.rotation) != 3:
            raise GeometryError("invalid_metric_coordinate_frames")
        for row in self.rotation:
            _vec(row)
        _vec(self.translation_m)
        r, s, t = self.rotation
        if (any(abs(dot(a, b) - (i == j)) > 1e-9 for i, a in enumerate(self.rotation)
                for j, b in enumerate(self.rotation)) or abs(dot(r, cross(s, t)) - 1) > 1e-9):
            raise GeometryError("rotation_must_be_proper_orthonormal")

    def vector(self, value: V3) -> V3:
        _vec(value)
        a, b, c = self.rotation
        return dot(a, value), dot(b, value), dot(c, value)

    def point(self, value: V3) -> V3:
        return add(self.vector(value), self.translation_m)

    def inverse(self) -> Rigid:
        swapped = transpose(self.rotation)
        reversed_shift = tuple(-dot(row, self.translation_m) for row in swapped)
        return Rigid(self.target, self.source, swapped, (reversed_shift[0], reversed_shift[1], reversed_shift[2]))

    def then(self, other: Rigid) -> Rigid:
        if self.target != other.source:
            raise GeometryError("metric_transform_frame_mismatch")
        return Rigid(self.source, other.target, multiply(other.rotation, self.rotation), other.point(self.translation_m))


@dataclass(frozen=True)
class WorldPoint:
    frame: str
    xyz_m: V3
    sigma_m: V3

    def __post_init__(self) -> None:
        text(self.frame, limit=128)
        _vec(self.xyz_m)
        _vec(self.sigma_m)
        for value in self.sigma_m:
            nonnegative(value)


@dataclass(frozen=True)
class Ray:
    frame: str
    origin_m: V3
    direction: V3

    def __post_init__(self) -> None:
        text(self.frame, limit=128)
        _vec(self.origin_m)
        _vec(self.direction)
        object.__setattr__(self, "direction", _unit(self.direction))

    def at(self, metres: float) -> V3:
        return add(self.origin_m, scale(self.direction, metres))


class CalibrationModel(StrEnum):
    SYNTHETIC_PINHOLE = "synthetic_pinhole"
    RECTIFIED_PINHOLE = "documented_rectified_pinhole"


@dataclass(frozen=True)
class Calibration:
    reference: str
    revision: str
    locator: str
    date: date
    method: str
    lens_setup: str
    model: CalibrationModel
    reported_rms_px: float
    pixel_sigma_px: V2
    principal_sigma_px: V2

    def __post_init__(self) -> None:
        for value in (self.reference, self.revision, self.locator, self.method, self.lens_setup):
            text(value, limit=256)
        if type(self.date) is not date or type(self.model) is not CalibrationModel:
            raise GeometryError("documented_optical_calibration_required")
        if len(self.pixel_sigma_px) != 2 or len(self.principal_sigma_px) != 2:
            raise GeometryError("optical_uncertainty_required")
        for error in (self.reported_rms_px, *self.pixel_sigma_px, *self.principal_sigma_px):
            nonnegative(error)


@dataclass(frozen=True)
class Intrinsics:
    raster: Raster
    fx_px: float
    fy_px: float
    cx_px: float
    cy_px: float
    skew_px: float = 0.0

    def __post_init__(self) -> None:
        positive(self.fx_px)
        positive(self.fy_px)
        for value in (self.cx_px, self.cy_px, self.skew_px):
            finite(value)


class OpticalRole(StrEnum):
    CAMERA = "camera"
    PROJECTOR = "projector"


@dataclass(frozen=True)
class PixelPrediction:
    pixel: Point2
    standard_uncertainty_px: V2
    axial_depth_m: float
    in_raster: bool
    calibration: Calibration
    status: str = field(default="estimated", init=False)


@dataclass(frozen=True)
class Optics:
    role: OpticalRole
    pixel_frame: Frame2
    intrinsics: Intrinsics
    world_to_optical: Rigid
    calibration: Calibration

    def __post_init__(self) -> None:
        if (type(self.role) is not OpticalRole or self.pixel_frame.unit is not Unit.PIXEL
                or type(self.calibration) is not Calibration):
            raise GeometryError("documented_optical_setup_required")

    @property
    def origin_m(self) -> V3:
        return self.world_to_optical.inverse().translation_m

    def project(self, point: WorldPoint) -> PixelPrediction:
        if point.frame != self.world_to_optical.source:
            raise GeometryError("world_coordinate_frame_mismatch")
        x, y, z = self.world_to_optical.point(point.xyz_m)
        if z <= EPS:
            raise GeometryError("point_behind_or_on_optical_plane")
        k = self.intrinsics
        px = k.cx_px + (k.fx_px * x + k.skew_px * y) / z
        py = k.cy_px + k.fy_px * y / z
        local = ((k.fx_px / z, k.skew_px / z, -(px - k.cx_px) / z), (0., k.fy_px / z, -(py - k.cy_px) / z))
        columns = transpose(self.world_to_optical.rotation)
        sigma = []
        for gradient, calibration in zip(local, self.calibration.pixel_sigma_px, strict=True):
            variance = sum((dot(gradient, axis) * error)**2
                           for axis, error in zip(columns, point.sigma_m, strict=True))
            sigma.append(sqrt(variance + calibration**2))
        return PixelPrediction(Point2(self.pixel_frame, (px, py)), (sigma[0], sigma[1]), z,
                               k.raster.contains((px, py)), self.calibration)

    def ray(self, pixel: Point2) -> Ray:
        if pixel.frame != self.pixel_frame:
            raise GeometryError("optical_pixel_frame_mismatch")
        k = self.intrinsics
        y = (finite(pixel.xy[1]) - k.cy_px) / k.fy_px
        x = (finite(pixel.xy[0]) - k.cx_px - k.skew_px * y) / k.fx_px
        backward = self.world_to_optical.inverse()
        return Ray(backward.target, backward.translation_m, backward.vector((x, y, 1.)))


@dataclass(frozen=True)
class LensShift:
    horizontal: Estimate
    vertical: Estimate


def lens_shift(device: Optics) -> LensShift:
    """Principal point relative to raster centre, positive right and down."""
    k = device.intrinsics
    sx, sy = device.calibration.principal_sigma_px
    facts = ("Principal point fraction of full raster dimensions, positive right/down.",
             "Uncertainty comes from the declared principal-point estimates.", device.calibration.reference)
    return LensShift(
        Estimate(k.cx_px / k.raster.width - .5, sx / k.raster.width, "fraction of width", facts),
        Estimate(k.cy_px / k.raster.height - .5, sy / k.raster.height, "fraction of height", facts),
    )


def _uv(uv: XY) -> V2:
    u, v = map(finite, uv)
    if not 0 <= u <= 1 or not 0 <= v <= 1:
        raise GeometryError("normalized_surface_coordinate_outside_unit_square")
    return u, v


def _surface_error(values: V3) -> None:
    _vec(values)
    for value in values:
        nonnegative(value)


def _local_ray(surface: Rigid, ray: Ray) -> Ray:
    if ray.frame != surface.target:
        raise GeometryError("surface_ray_frame_mismatch")
    local = surface.inverse()
    return Ray(local.target, local.point(ray.origin_m), local.vector(ray.direction))


class Surface(Protocol):
    @property
    def area_m2(self) -> float: ...
    def point(self, uv: XY) -> WorldPoint: ...
    def intersect(self, ray: Ray) -> float | None: ...


@dataclass(frozen=True)
class Plane:
    local_to_world: Rigid
    width_m: float
    height_m: float
    sigma_world_m: V3
    reference: str

    def __post_init__(self) -> None:
        positive(self.width_m)
        positive(self.height_m)
        _surface_error(self.sigma_world_m)
        text(self.reference, limit=256)

    @property
    def area_m2(self) -> float:
        return self.width_m * self.height_m

    def point(self, uv: XY) -> WorldPoint:
        u, v = _uv(uv)
        xyz = self.local_to_world.point(((u - .5) * self.width_m, (v - .5) * self.height_m, 0.))
        return WorldPoint(self.local_to_world.target, xyz, self.sigma_world_m)

    def tangents(self, uv: XY) -> tuple[V3, V3]:
        _uv(uv)
        return self.local_to_world.vector((1., 0., 0.)), self.local_to_world.vector((0., 1., 0.))

    def intersect(self, ray: Ray) -> float | None:
        local = _local_ray(self.local_to_world, ray)
        if abs(local.direction[2]) <= EPS:
            return None
        distance = -local.origin_m[2] / local.direction[2]
        x, y, _ = local.at(distance)
        return distance if (
            distance > EPS and abs(x) <= self.width_m / 2 + EPS and abs(y) <= self.height_m / 2 + EPS
        ) else None


@dataclass(frozen=True)
class Cylinder:
    """Finite angular patch on a cylinder with a local vertical Y axis."""

    local_to_world: Rigid
    radius_m: float
    height_m: float
    start_rad: float
    sweep_rad: float
    sigma_world_m: V3
    reference: str

    def __post_init__(self) -> None:
        positive(self.radius_m)
        positive(self.height_m)
        _surface_error(self.sigma_world_m)
        text(self.reference, limit=256)
        if abs(finite(self.start_rad)) > 2 * pi or not 0 < finite(self.sweep_rad) <= 2 * pi:
            raise GeometryError("invalid_cylinder_angle_range")

    @property
    def area_m2(self) -> float:
        return self.radius_m * self.sweep_rad * self.height_m

    def chord_error_m(self, segments: int) -> float:
        if type(segments) is not int or not 1 <= segments <= 4096:
            raise GeometryError("invalid_curve_subdivision")
        return self.radius_m * (1 - cos(self.sweep_rad / (2 * segments)))

    def point(self, uv: XY) -> WorldPoint:
        u, v = _uv(uv)
        angle = self.start_rad + u * self.sweep_rad
        xyz = self.local_to_world.point((self.radius_m * sin(angle), (v - .5) * self.height_m, self.radius_m * cos(angle)))
        return WorldPoint(self.local_to_world.target, xyz, self.sigma_world_m)

    def tangents(self, uv: XY) -> tuple[V3, V3]:
        u, _ = _uv(uv)
        angle = self.start_rad + u * self.sweep_rad
        return self.local_to_world.vector((cos(angle), 0., -sin(angle))), self.local_to_world.vector((0., 1., 0.))

    def intersect(self, ray: Ray) -> float | None:
        local = _local_ray(self.local_to_world, ray)
        x, _, z = local.origin_m
        dx, _, dz = local.direction
        a, half_b = dx**2 + dz**2, x * dx + z * dz
        if a <= EPS**2:
            return None
        c = x**2 + z**2 - self.radius_m**2
        discriminant = half_b**2 - a * c
        if discriminant < 0:
            return None
        q = -half_b - copysign(sqrt(discriminant), half_b)
        roots = sorted((q / a, c / q)) if q else (0.,)
        for distance in roots:
            if distance <= EPS:
                continue
            px, py, pz = local.at(distance)
            angle = (atan2(px, pz) - self.start_rad) % (2 * pi)
            if abs(py) <= self.height_m / 2 + EPS and (angle <= self.sweep_rad + EPS or angle >= 2 * pi - EPS):
                return distance
        return None


@dataclass(frozen=True)
class SurfaceDensity:
    u: Estimate
    v: Estimate


def surface_density(device: Optics, surface: Plane | Cylinder, uv: XY) -> SurfaceDensity:
    """Local raster pixels per surface metre along the two unit tangents."""
    point = surface.point(uv)
    if point.frame != device.world_to_optical.source:
        raise GeometryError("world_coordinate_frame_mismatch")
    x, y, z = device.world_to_optical.point(point.xyz_m)
    if z <= EPS:
        raise GeometryError("point_behind_or_on_optical_plane")
    k = device.intrinsics
    horizontal, vertical = k.fx_px * x + k.skew_px * y, k.fy_px * y
    columns = transpose(device.world_to_optical.rotation)
    assumptions = ("Local differential along unit surface tangents.",
                   "First-order independent point uncertainty, conditional on fixed tangents, pose and intrinsics.",
                   surface.reference, device.calibration.reference)

    def density(tangent: V3) -> Estimate:
        dx, dy, dz = device.world_to_optical.vector(tangent)
        a, b = k.fx_px * dx + k.skew_px * dy, k.fy_px * dy
        u, v = a / z - horizontal * dz / z**2, b / z - vertical * dz / z**2
        magnitude = hypot(u, v)
        if magnitude <= EPS:
            raise GeometryError("unresolved_projected_tangent")
        grad_u = (-k.fx_px * dz / z**2, -k.skew_px * dz / z**2, -a / z**2 + 2 * horizontal * dz / z**3)
        grad_v = (0., -k.fy_px * dz / z**2, -b / z**2 + 2 * vertical * dz / z**3)
        gradient = add(scale(grad_u, u / magnitude), scale(grad_v, v / magnitude))
        sigma = sqrt(sum((dot(gradient, axis) * error)**2
                         for axis, error in zip(columns, point.sigma_m, strict=True)))
        return Estimate(magnitude, sigma, "px/m", assumptions)

    u_tangent, v_tangent = surface.tangents(uv)
    return SurfaceDensity(density(u_tangent), density(v_tangent))


@dataclass(frozen=True)
class Triangle:
    frame: str
    vertices: tuple[V3, V3, V3]

    def __post_init__(self) -> None:
        text(self.frame, limit=128)
        if len(self.vertices) != 3:
            raise GeometryError("invalid_occluder")
        for point in self.vertices:
            _vec(point)
        a, b, c = self.vertices
        area = cross(sub(b, a), sub(c, a))
        if dot(area, area) <= EPS**4:
            raise GeometryError("degenerate_occluder")

    def intersect(self, ray: Ray) -> float | None:
        if self.frame != ray.frame:
            raise GeometryError("occluder_ray_frame_mismatch")
        a, b, c = self.vertices
        ab, ac = sub(b, a), sub(c, a)
        p = cross(ray.direction, ac)
        div = dot(ab, p)
        if abs(div) <= EPS * sqrt(dot(ab, ab) * dot(ac, ac)):
            return None
        d = sub(ray.origin_m, a)
        u = dot(d, p) / div
        if not -EPS <= u <= 1 + EPS:
            return None
        q = cross(d, ab)
        v = dot(ray.direction, q) / div
        distance = dot(ac, q) / div
        return distance if v >= -EPS and u + v <= 1 + EPS and distance > EPS else None


class Visibility(StrEnum):
    VISIBLE = "visible_in_model"
    BEHIND = "behind_optics"
    OUTSIDE = "outside_raster"
    OCCLUDED = "occluded_in_model"
    MASKED = "outside_blend_region"


@dataclass(frozen=True)
class BlendRegion:
    """An axis-aligned feather/mask in continuous projector pixel coordinates."""

    left: float
    top: float
    right: float
    bottom: float
    feather_x: float
    feather_y: float
    response: Measurement

    def __post_init__(self) -> None:
        if not nonnegative(self.left) < positive(self.right) or not nonnegative(self.top) < positive(self.bottom):
            raise GeometryError("invalid_blend_rectangle")
        if (nonnegative(self.feather_x) * 2 > self.right - self.left
                or nonnegative(self.feather_y) * 2 > self.bottom - self.top):
            raise GeometryError("blend_feather_exceeds_rectangle")
        positive(self.response.nominal)

    def feather(self, point: XY) -> tuple[float, V2]:
        x, y = map(float, point)
        dx, dy = min(x - self.left, self.right - x), min(y - self.top, self.bottom - y)
        if not self.left <= x < self.right or not self.top <= y < self.bottom:
            return 0., (dx, dy)
        fx = min(1., dx / self.feather_x) if self.feather_x else 1.
        fy = min(1., dy / self.feather_y) if self.feather_y else 1.
        return fx * fy, (dx, dy)


@dataclass(frozen=True)
class Projector:
    id: str
    optics: Optics
    blend: BlendRegion

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        raster = self.optics.intrinsics.raster
        if self.optics.role is not OpticalRole.PROJECTOR or self.blend.right > raster.width or self.blend.bottom > raster.height:
            raise GeometryError("blend_region_outside_projector_raster")


@dataclass(frozen=True)
class WarpTarget:
    projector: str
    pixel: PixelPrediction | None
    visibility: Visibility
    feather: float
    weight: float
    drive: Estimate | None
    drive_exceeds_range: bool
    near_mask_edge: bool


@dataclass(frozen=True)
class WarpPoint:
    uv: V2
    point: WorldPoint
    targets: tuple[WarpTarget, ...]


def _visibility(projector: Projector, surface: Surface, point: WorldPoint,
                blockers: tuple[Triangle, ...]) -> tuple[Visibility, PixelPrediction | None, float, bool]:
    device = projector.optics
    if point.frame != device.world_to_optical.source:
        raise GeometryError("world_coordinate_frame_mismatch")
    if device.world_to_optical.point(point.xyz_m)[2] <= EPS:
        return Visibility.BEHIND, None, 0., False
    pixel = device.project(point)
    feather, edge = projector.blend.feather(pixel.pixel.xy)
    axes = tuple(zip(edge, pixel.standard_uncertainty_px, strict=True))
    near = all(distance >= -sigma for distance, sigma in axes) and any(abs(distance) <= sigma for distance, sigma in axes)
    if not pixel.in_raster:
        return Visibility.OUTSIDE, pixel, 0., near
    offset = sub(point.xyz_m, device.origin_m)
    target_metres = hypot(*offset)
    ray = Ray(point.frame, device.origin_m, offset)
    hits = (surface.intersect(ray), *(obstacle.intersect(ray) for obstacle in blockers))
    if any(distance is not None and distance < target_metres - EPS for distance in hits):
        return Visibility.OCCLUDED, pixel, 0., False
    return (Visibility.VISIBLE if feather else Visibility.MASKED), pixel, feather, near


def warp(surface: Surface, projectors: tuple[Projector, ...], uv: XY, blockers: tuple[Triangle, ...] = ()) -> WarpPoint:
    """Project a measured surface parameter to each modeled projector and normalize light weights."""
    if not 1 <= len(projectors) <= 8 or len({item.id for item in projectors}) != len(projectors) or len(blockers) > 128:
        raise GeometryError("invalid_projection_inventory")
    point = surface.point(uv)
    if any(item.frame != point.frame for item in blockers):
        raise GeometryError("occluder_scene_frame_mismatch")
    samples = tuple((item, *_visibility(item, surface, point, blockers)) for item in projectors)
    total = sum(row[3] for row in samples)
    targets = []
    for item, status, pixel, feather, near in samples:
        weight = feather / total if total else 0.
        response = item.blend.response
        drive = None
        clipped = False
        if weight:
            value = weight / response.nominal
            clipped = value > 1.
            drive = Estimate(value, value * response.sigma / response.nominal, "linear drive fraction", (
                "Unit target linear light and additive response. Ambient light and black level are excluded.",
                "Conditional on the nominal feather geometry. Response uncertainty is propagated to first order.",
                response.source,
            ))
        targets.append(WarpTarget(item.id, pixel, status, feather, weight, drive, clipped, near))
    return WarpPoint(_uv(uv), point, tuple(targets))


@dataclass(frozen=True)
class Coverage:
    resolution: int
    sample_count: int
    surface_m2: float
    per_projector_m2: tuple[tuple[str, float], ...]
    overlap_m2: float
    uncovered_m2: float
    uncertain_edge_m2: float
    drive_exceeds_range_m2: float


@dataclass(frozen=True)
class CoverageEstimate:
    coarse: Coverage
    refined: Coverage
    overlap_grid_delta_m2: float
    uncovered_grid_delta_m2: float
    surface_reference: str
    projector_calibrations: tuple[tuple[str, Calibration], ...]
    assumptions: tuple[str, ...]
    status: str = field(default="estimated", init=False)


def coverage(surface: Plane | Cylinder, projectors: tuple[Projector, ...], resolution: int,
             blockers: tuple[Triangle, ...] = ()) -> CoverageEstimate:
    """Equal-area midpoint counts for planes/cylinders. Grid deltas are sensitivity, not confidence bounds."""
    if type(surface) not in (Plane, Cylinder) or type(resolution) is not int or not 2 <= resolution <= 48:
        raise GeometryError("invalid_coverage_grid")

    def evaluate(n: int) -> Coverage:
        counts = dict.fromkeys((item.id for item in projectors), 0)
        overlap = uncovered = uncertain = clipped = 0
        for row in range(n):
            for col in range(n):
                sample = warp(surface, projectors, ((col + .5) / n, (row + .5) / n), blockers)
                lit = tuple(item for item in sample.targets if item.weight > 0)
                for item in lit:
                    counts[item.projector] += 1
                overlap += len(lit) > 1
                uncovered += not lit
                uncertain += any(item.near_mask_edge for item in sample.targets)
                clipped += any(item.drive_exceeds_range for item in sample.targets)
        unit = surface.area_m2 / n**2
        return Coverage(n, n**2, surface.area_m2, tuple((key, count * unit) for key, count in sorted(counts.items())),
                        overlap * unit, uncovered * unit, uncertain * unit, clipped * unit)

    coarse, fine = evaluate(resolution), evaluate(2 * resolution)
    return CoverageEstimate(coarse, fine, abs(coarse.overlap_m2 - fine.overlap_m2),
                            abs(coarse.uncovered_m2 - fine.uncovered_m2), surface.reference,
                            tuple(sorted((item.id, item.optics.calibration) for item in projectors)),
                            ("Equal-area midpoint samples over the supplied plane or cylindrical patch.",
                             "Grid deltas measure sampling sensitivity. Narrow uncovered areas can be missed.",
                             "Mask-edge uncertainty uses declared pixel uncertainties and holds geometry fixed."))


@dataclass(frozen=True)
class OpticalCheck:
    point: WorldPoint
    observed: Point2
    pick_sigma_px: V2


def optical_alignment(device: Optics, independent: tuple[OpticalCheck, ...]) -> Alignment:
    if not independent or len(independent) > 256 or len({item.point.xyz_m for item in independent}) != len(independent):
        raise GeometryError("independent_optical_checks_required")
    differences = []
    sigma_squared = []
    for item in independent:
        prediction = device.project(item.point)
        if item.observed.frame != device.pixel_frame or len(item.pick_sigma_px) != 2:
            raise GeometryError("optical_check_frame_or_uncertainty_mismatch")
        differences.append(hypot(*(a - b for a, b in zip(prediction.pixel.xy, item.observed.xy, strict=True))))
        sigma_squared.append(sum(a**2 + nonnegative(b)**2 for a, b in zip(
            prediction.standard_uncertainty_px, item.pick_sigma_px, strict=True,
        )))
    return Alignment(len(differences), sqrt(fmean(r**2 for r in differences)), max(differences),
                     sqrt(fmean(sigma_squared)), Unit.PIXEL, "declared_independent_optical_check")


@dataclass(frozen=True)
class ProjectorObservation:
    projector: str
    observed: Point2
    pick_sigma_px: V2


@dataclass(frozen=True)
class SeamCheck:
    uv: XY
    observations: tuple[ProjectorObservation, ...]


@dataclass(frozen=True)
class SeamAlignment:
    surface_reference: str
    observation_reference: str
    projectors: tuple[tuple[str, Alignment], ...]
    status: str = field(default="estimated", init=False)


def seam_alignment(surface: Plane | Cylinder, projectors: tuple[Projector, ...], checks: tuple[SeamCheck, ...],
                   observation_reference: str, blockers: tuple[Triangle, ...] = ()) -> SeamAlignment:
    """Score common independent overlap marks in each projector's own raster."""
    text(observation_reference, limit=256)
    if not 2 <= len(projectors) <= 8 or not 1 <= len(checks) <= 256:
        raise GeometryError("shared_overlap_checks_required")
    scores: dict[str, list[OpticalCheck]] = {item.id: [] for item in projectors}
    for check in checks:
        samples = warp(surface, projectors, check.uv, blockers)
        observations = {item.projector: item for item in check.observations}
        if len(check.observations) != len(scores) or observations.keys() != scores.keys():
            raise GeometryError("one_overlap_observation_per_projector_required")
        if any(target.visibility is not Visibility.VISIBLE for target in samples.targets):
            raise GeometryError("seam_check_outside_common_overlap")
        for key, observation in observations.items():
            scores[key].append(OpticalCheck(samples.point, observation.observed, observation.pick_sigma_px))
    per_projector = tuple((item.id, optical_alignment(item.optics, tuple(scores[item.id])))
                          for item in sorted(projectors, key=lambda item: item.id))
    return SeamAlignment(surface.reference, observation_reference, per_projector)
