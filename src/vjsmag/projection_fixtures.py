"""Reproducible analytic examples and diagrams for the mapping geometry APIs."""

from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import date
from fractions import Fraction
from html import escape
import json
from math import hypot, pi, sqrt
from pathlib import Path

from .projection_math import (
    Control, Frame2, Measurement, PlanarAssumptions, Point2, Raster, Unit, V2, XY, fit_numpy, fit_reference,
    planar_alignment, sub, throw_plan,
)
from .projection_scene import (
    IDENTITY, BlendRegion, Calibration, CalibrationModel, Cylinder, Intrinsics, OpticalCheck, OpticalRole, Optics,
    Plane, Projector, ProjectorObservation, Rigid, SeamCheck, Triangle, coverage, lens_shift, optical_alignment,
    seam_alignment, surface_density, warp,
)

MAP = Frame2("fixture-plane", Unit.METRE)
IMAGE = Frame2("fixture-camera-raster", Unit.PIXEL)
PLANE_ASSUMPTIONS = PlanarAssumptions("fixture-planar-grid", "synthetic closed-form rational input", "rectified pinhole")
RASTER = Raster(800, 600, Fraction(1))
SIGMA = (.008, .008, .012)
CALIBRATION = Calibration(
    "urn:vjsmag:synthetic:optical-fixture", "r1", "analytic pinhole parameters", date(2026, 8, 1),
    "Constructed from specified focal lengths, pose and principal point.", "fixed synthetic lens",
    CalibrationModel.SYNTHETIC_PINHOLE, 0., (.25, .25), (.25, .25),
)
TRAIN: tuple[XY, ...] = ((0, 0), (4, 0), (0, 2), (4, 2))
CHECKS: tuple[XY, ...] = ((1, 1), (3, 1), (2, Fraction(1, 2)), (2, Fraction(3, 2)))
EXTRA_TRAIN: tuple[XY, ...] = ((1, 0), (3, 0), (1, 2), (3, 2))


def plane_target(uv: XY) -> XY:
    """Independent rational oracle for the 2D benchmark."""
    u, v = (Fraction(value) for value in uv)
    divisor = 1 + u / 5 + v / 10
    return (210 * u + 30 * v + 180) / divisor, (22 * u + 160 * v + 100) / divisor


def control(uv: XY, shift: XY = (0, 0)) -> Control:
    x, y = plane_target(uv)
    return Control(Point2(MAP, uv), Point2(IMAGE, (x + shift[0], y + shift[1])), (.002, .002), (.5, .5))


def _device(name: str, role: OpticalRole, x: float = 0., z: float = 0., focal: float = 800.) -> Optics:
    pose = Rigid("fixture-world", name + "-optical", IDENTITY, (-x, 0., -z))
    return Optics(role, Frame2(name + "-pixels", Unit.PIXEL), Intrinsics(RASTER, focal, focal, 400., 300.), pose, CALIBRATION)


def _projector(name: str, x: float, z: float, focal: float) -> Projector:
    return Projector(name, _device(name, OpticalRole.PROJECTOR, x, z, focal),
                     BlendRegion(0., 0., 800., 600., 100., 80., Measurement(1., .03, "synthetic equal-light assumption")))


CAMERA = _device("camera", OpticalRole.CAMERA)
FLAT = Plane(Rigid("fixture-flat-local", "fixture-world", IDENTITY, (0., 0., 6.)), 8., 4., SIGMA, "synthetic rectangular wall")
CURVE = Cylinder(Rigid("fixture-curve-local", "fixture-world", IDENTITY, (0., 0., 8.)), 3., 3., 2 * pi / 3, 2 * pi / 3,
                 SIGMA, "synthetic surveyed circular arc")
FLAT_PROJECTORS = (_projector("left", -1., 0., 800.), _projector("right", 1., 0., 800.))
CURVED_PROJECTORS = (_projector("left", -1.3, .75, 850.), _projector("right", 1.3, .75, 850.))
BLOCKER = (
    Triangle("fixture-world", ((-.82, -.45, 3.), (-.3, -.45, 3.), (-.3, .55, 3.))),
    Triangle("fixture-world", ((-.82, -.45, 3.), (-.3, .55, 3.), (-.82, .55, 3.))),
)


def benchmark(*, numpy: bool = False) -> dict:
    fit = fit_reference(tuple(map(control, TRAIN)), PLANE_ASSUMPTIONS)
    planar = planar_alignment(fit, tuple(map(control, CHECKS)))
    offset = planar_alignment(fit, tuple(control(point, (3, 4)) for point in CHECKS))
    flat_coverage = coverage(FLAT, FLAT_PROJECTORS, 12)
    curved_coverage = coverage(CURVE, CURVED_PROJECTORS, 12, BLOCKER)
    unblocked = coverage(CURVE, CURVED_PROJECTORS, 12)
    oracle = ((.25, .25, 1.5, -.75, 8 - 1.5 * sqrt(3)),
              (.5, .5, 0., 0., 5.),
              (.75, .75, -1.5, .75, 8 - 1.5 * sqrt(3)))
    checks = []
    roundtrip_errors = []
    for u, v, x, y, z in oracle:
        measured = Point2(CAMERA.pixel_frame, (400 + 800 * x / z, 300 + 800 * y / z))
        sample = CURVE.point((u, v))
        checks.append(OpticalCheck(sample, measured, (.5, .5)))
        ray = CAMERA.ray(measured)
        hit = CURVE.intersect(ray)
        if hit is None:
            raise RuntimeError("synthetic_ray_failed_to_find_cylinder")
        roundtrip_errors.append(hypot(*sub(ray.at(hit), (x, y, z))))
    flat_centre = warp(FLAT, FLAT_PROJECTORS, (.5, .5))
    seam_checks = tuple(SeamCheck((x / 8 + .5, y / 4 + .5), tuple(
        ProjectorObservation(projector.id, Point2(projector.optics.pixel_frame,
                                                   (400 + 800 * (x - lens_x) / 6 + dx, 300 + 800 * y / 6 + dy)),
                             (.5, .5))
        for projector, lens_x, dx, dy in zip(FLAT_PROJECTORS, (-1, 1), (0, 3), (0, 4), strict=True)
    )) for x, y in ((-1., -.5), (0., .5), (1., 0.)))
    result = {
        "status": "estimated_synthetic_only",
        "plane_reference": asdict(planar),
        "plane_deliberate_3_4_px_offset": asdict(offset),
        "camera_curved_holdout": asdict(optical_alignment(CAMERA, tuple(checks))),
        "curved_ray_maximum_error_m": max(roundtrip_errors),
        "curved_chord_bound_at_16_segments_m": CURVE.chord_error_m(16),
        "plane_centre_camera_density": asdict(surface_density(CAMERA, FLAT, (.5, .5))),
        "curved_centre_camera_density": asdict(surface_density(CAMERA, CURVE, (.5, .5))),
        "plane_coverage": asdict(flat_coverage),
        "plane_overlap_independent_reference_m2": 16,
        "plane_centre_blend_weights": [sample.weight for sample in flat_centre.targets],
        "plane_seam_right_deliberate_3_4_px_offset": asdict(seam_alignment(
            FLAT, FLAT_PROJECTORS, seam_checks, "synthetic independent planar seam marks")),
        "curved_coverage": asdict(curved_coverage),
        "curved_without_occluder": asdict(unblocked),
        "throw_example": asdict(throw_plan(Measurement(10., .02, "synthetic axial distance"),
                                           Measurement(2., .01, "synthetic same-zoom throw ratio"),
                                           Raster(1920, 1080, Fraction(1)))),
        "lens_shift_example": asdict(lens_shift(replace(CAMERA, intrinsics=replace(CAMERA.intrinsics, cx_px=420., cy_px=270.)))),
        "numpy_fit": None,
    }
    if numpy:
        perturbations = ((.4, -.4), (-.5, .3), (.3, -.3), (-.2, .5),
                         (.25, -.25), (-.4, .45), (-.3, .2), (.4, -.3))
        fit_noisy = fit_numpy(tuple(control(point, error) for point, error in zip(
            (*TRAIN, *EXTRA_TRAIN), perturbations, strict=True,
        )), PLANE_ASSUMPTIONS)
        result["numpy_fit"] = {
            "training_controls": len(fit_noisy.training), "normalized_condition": fit_noisy.normalized_condition,
            "alignment": asdict(planar_alignment(fit_noisy, tuple(map(control, CHECKS)))),
        }
    return result


_INK = "#14273b"
_MUTED = "#49617a"
_BORDER = "#c8d6e5"
_BLUE = "#236bbb"
_TEAL = "#087d8e"
_ORANGE = "#b74b21"
_PURPLE = "#6d48a6"


def _label(x: float, y: float, value: str, *, size: int = 14, color: str = _INK, bold: bool = False) -> str:
    return (f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" fill="{color}"'
            + (' font-weight="700"' if bold else "") + f'>{escape(value)}</text>')


def _line(a: V2, b: V2, stroke: str, width: float = 1.2) -> str:
    return (f'<line x1="{a[0]:.2f}" y1="{a[1]:.2f}" x2="{b[0]:.2f}" y2="{b[1]:.2f}" '
            f'stroke="{stroke}" stroke-width="{width}"/>')


def _circle(p: V2, radius: float, fill: str) -> str:
    return f'<circle cx="{p[0]:.2f}" cy="{p[1]:.2f}" r="{radius}" fill="{fill}" stroke="#fff" stroke-width="1"/>'


def _svg(title: str, description: str, elements: list[str], height: int) -> str:
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="{height}" viewBox="0 0 1000 {height}" role="img">',
        f"<title>{escape(title)}</title>", f"<desc>{escape(description)}</desc>",
        f'<rect width="1000" height="{height}" fill="#f3f7fb"/>',
        '<g font-family="DejaVu Sans, sans-serif">',
        _label(32, 46, title, size=28, bold=True), _label(32, 72, description, color=_MUTED),
        *elements, "</g>", "</svg>", "",
    ])


def planar_diagram() -> str:
    fit = fit_reference(tuple(map(control, TRAIN)), PLANE_ASSUMPTIONS)

    def xy(uv: XY) -> V2:
        return 64 + float(uv[0]) * 85, 206 + float(uv[1]) * 95

    def image(p: XY) -> V2:
        result = fit.forward(Point2(MAP, p)).xy
        return 548 + float(result[0]) * .49, 146 + float(result[1]) * .49

    objects = [
        '<rect x="30" y="106" width="430" height="376" rx="8" fill="#ffffff"/>',
        '<rect x="520" y="106" width="450" height="376" rx="8" fill="#ffffff"/>',
        _label(50, 133, "Survey plane · metres", bold=True),
        _label(540, 133, "Rectified raster · pixels", bold=True),
        '<rect x="548" y="146" width="392" height="294" fill="#f8fbff" stroke="#c8d6e5"/>',
        _label(64, 423, "u → right     v ↓ down", color=_MUTED),
        _label(548, 462, "0,0 at raster edge     800 × 600", color=_MUTED),
    ]
    edges = [((u, 0), (u, 2)) for u in range(5)] + [((0, Fraction(v, 2)), (4, Fraction(v, 2))) for v in range(5)]
    for left, right in edges:
        objects.append(_line(xy(left), xy(right), _BLUE))
        objects.append(_line(image(left), image(right), _BLUE))
    for group, color in ((TRAIN, _ORANGE), (CHECKS, _TEAL)):
        for coordinate in group:
            objects.extend((_circle(xy(coordinate), 5, color), _circle(image(coordinate), 5, color)))
    objects.extend([
        _circle((50, 515), 5, _ORANGE), _label(64, 520, "Fit control"),
        _circle((181, 515), 5, _TEAL), _label(195, 520, "Independent check"),
        _label(520, 520, "Fit and checks use separate synthetic points.", color=_MUTED),
    ])
    return _svg("Planar homography", "A measured coordinate grid and its projective image in a synthetic camera.", objects, 548)


def curved_diagram() -> str:
    def cross_section(point: tuple[float, float, float]) -> V2:
        return 250 + point[0] * 53, 458 - point[2] * 48

    def color(count: int) -> str:
        return ("#e6edf5", _BLUE, _PURPLE)[min(count, 2)]

    objects = [
        '<rect x="30" y="102" width="430" height="391" rx="8" fill="#ffffff"/>',
        '<rect x="520" y="102" width="450" height="391" rx="8" fill="#ffffff"/>',
        _label(53, 131, "Top view · X/Z in metres", bold=True),
        _label(544, 131, "Curved surface · normalized UV", bold=True),
        _line((65, 458), (430, 458), _BORDER),
        _line((250, 458), (250, 142), _BORDER),
        _label(413, 478, "X →", color=_MUTED),
        _label(260, 153, "Z ↑", color=_MUTED),
    ]
    for item in CURVED_PROJECTORS:
        point = cross_section(item.optics.origin_m)
        centre = cross_section(CURVE.point((.5, .5)).xyz_m)
        objects.extend((_line(point, centre, _BORDER), _circle(point, 6, _BLUE),
                        _label(point[0] - 25, point[1] + 21, item.id, color=_BLUE)))
    camera = cross_section(CAMERA.origin_m)
    objects.extend((_circle(camera, 5, _TEAL), _label(camera[0] - 26, camera[1] + 22, "camera", color=_TEAL)))
    edge = tuple(cross_section(CURVE.point((index / 48, .5)).xyz_m) for index in range(49))
    for a, b in zip(edge, edge[1:]):
        objects.append(_line(a, b, _MUTED, 1.6))
    for index in range(1, 32):
        sample = warp(CURVE, CURVED_PROJECTORS, (index / 32, .5), BLOCKER)
        objects.append(_circle(cross_section(sample.point.xyz_m), 4, color(sum(item.weight > 0 for item in sample.targets))))
    objects.append(_line(cross_section(BLOCKER[0].vertices[0]), cross_section(BLOCKER[0].vertices[1]), _ORANGE, 5))
    objects.append(_label(105, 305, "occluder", color=_ORANGE))
    for row in range(16):
        for col in range(32):
            sample = warp(CURVE, CURVED_PROJECTORS, ((col + .5) / 32, (row + .5) / 16), BLOCKER)
            fill = color(sum(target.weight > 0 for target in sample.targets))
            objects.append(f'<rect x="{548 + col * 12}" y="{158 + row * 17}" width="12" height="17" fill="{fill}"/>')
    objects.extend([
        _label(548, 458, "u → angular position     v ↓ height", color=_MUTED),
        _circle((50, 525), 5, color(0)), _label(64, 530, "Uncovered"),
        _circle((178, 525), 5, color(1)), _label(192, 530, "One projector"),
        _circle((329, 525), 5, color(2)), _label(343, 530, "Overlap"),
        _label(548, 530, "Midpoint samples include geometric occlusion.", color=_MUTED),
    ])
    return _svg("Curved projection and overlap", "Synthetic cylinder, two projectors and a separate blocking surface.", objects, 552)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vjsmag.projection_fixtures")
    commands = parser.add_subparsers(dest="command", required=True)
    metrics = commands.add_parser("benchmark")
    metrics.add_argument("--numpy", action="store_true")
    diagrams = commands.add_parser("diagrams")
    diagrams.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    if args.command == "benchmark":
        print(json.dumps(benchmark(numpy=args.numpy), sort_keys=True, indent=2, default=str, allow_nan=False))
    else:
        args.directory.mkdir(parents=True, exist_ok=True)
        for name, svg in (("planar-homography.svg", planar_diagram()), ("curved-overlap.svg", curved_diagram())):
            (args.directory / name).write_text(svg, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
