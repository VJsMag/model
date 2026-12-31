"""Synthetic reference checks independent of a real projector or camera."""

from dataclasses import replace
from fractions import Fraction
from importlib.util import find_spec
from math import hypot, pi, sqrt
from pathlib import Path
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from vjsmag.projection_fixtures import (
    BLOCKER, CAMERA, CHECKS, CURVE, CURVED_PROJECTORS, EXTRA_TRAIN, FLAT, FLAT_PROJECTORS, IMAGE,
    MAP, PLANE_ASSUMPTIONS, TRAIN, benchmark, control, curved_diagram, planar_diagram,
)
from vjsmag.projection_math import (
    Control, Frame2, GeometryError, Measurement, Point2, Raster, Unit,
    fit_numpy, fit_reference, measured_throw_ratio, planar_alignment, throw_plan,
)
from vjsmag.projection_scene import (
    IDENTITY, BlendRegion, OpticalCheck, OpticalRole, Projector, ProjectorObservation, Ray, Rigid, SeamCheck,
    Triangle, Visibility, WorldPoint, coverage, lens_shift, optical_alignment, seam_alignment, surface_density, warp,
)


class HomographyTests(unittest.TestCase):
    def test_exact_planar_fit_and_independently_offset_controls(self):
        fit = fit_reference(tuple(map(control, TRAIN)), PLANE_ASSUMPTIONS)
        # From the independent rational oracle at metric (2,1): denominator is 3/2.
        sample = fit.forward(Point2(MAP, (2, 1)))
        self.assertAlmostEqual(sample.xy[0], 420.)
        self.assertAlmostEqual(sample.xy[1], Fraction(608, 3))
        back = fit.backward(sample)
        for actual, expected in zip(back.xy, (2, 1)):
            self.assertAlmostEqual(actual, expected)
        result = planar_alignment(fit, tuple(map(control, CHECKS)))
        self.assertLess(result.rms, 1e-10)
        self.assertGreater(result.conditional_pick_rms, .7)
        self.assertIs(result.unit, Unit.PIXEL)
        biased = planar_alignment(fit, tuple(control(point, (3, 4)) for point in CHECKS))
        self.assertAlmostEqual(biased.rms, 5.)
        self.assertAlmostEqual(biased.maximum, 5.)
        self.assertEqual(biased.status, "estimated")

    def test_exact_reference_does_not_assume_last_coefficient_nonzero(self):
        # Apply H = [[1,0,2],[0,1,1],[1,0,0]] on the positive-X chart.
        controls = tuple(Control(Point2(MAP, (x, y)), Point2(IMAGE, (Fraction(x+2, x), Fraction(y+1, x))),
                                 (0., 0.), (0., 0.)) for x, y in ((1, 0), (2, 0), (1, 2), (2, 2)))
        fitted = fit_reference(controls, PLANE_ASSUMPTIONS)
        point = fitted.forward(Point2(MAP, (Fraction(3, 2), 1)))
        self.assertAlmostEqual(point.xy[0], Fraction(7, 3))
        self.assertAlmostEqual(point.xy[1], Fraction(4, 3))
        with self.assertRaisesRegex(GeometryError, "point_on_projective_horizon"):
            fitted.forward(Point2(MAP, (0, 1)))

    def test_invalid_points_and_mixed_units_are_rejected(self):
        valid = tuple(map(control, TRAIN))
        for points, reason in (
            (valid[:3], "four_controls_required"),
            ((*valid[:3], valid[2]), "duplicate_or_unresolved_controls"),
            (tuple(map(control, ((0, 0), (1, 1), (2, 2), (3, 3)))), "collinear_or_unstable_controls"),
            (tuple(map(control, ((0, 0), (1, 1), (2, 2 + 1e-13), (3, 0)))), "collinear_or_unstable_controls"),
            ((*valid[:3], replace(valid[3], source=Point2(Frame2("other", Unit.METRE), (4, 2)))),
             "mixed_control_coordinate_frames"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(GeometryError, reason):
                fit_reference(points, PLANE_ASSUMPTIONS)
        horizon = tuple(Control(Point2(MAP, (x, y)), Point2(IMAGE, (Fraction(x+2, x), Fraction(y+1, x))),
                                (0., 0.), (0., 0.)) for x, y in ((-1, 0), (1, 0), (-1, 2), (1, 2)))
        with self.assertRaisesRegex(GeometryError, "projective_horizon_crosses"):
            fit_reference(horizon, PLANE_ASSUMPTIONS)
        fitted = fit_reference(valid, PLANE_ASSUMPTIONS)
        with self.assertRaisesRegex(GeometryError, "homography_coordinate_frame_mismatch"):
            fitted.forward(Point2(IMAGE, (1, 2)))
        with self.assertRaisesRegex(GeometryError, "holdout_overlaps_or_repeats_fit"):
            planar_alignment(fitted, (valid[0],))
        with self.assertRaisesRegex(GeometryError, "finite_bounded_coordinate_required"):
            Point2(MAP, (float("nan"), 1))
        with self.assertRaisesRegex(GeometryError, "documented_planar_assumptions_required"):
            fit_reference(valid, None)

    @unittest.skipUnless(find_spec("numpy"), "optional NumPy backend is not installed")
    def test_numpy_overdetermined_fit_and_rank_deficiency(self):
        fit = fit_numpy(tuple(map(control, (*TRAIN, *EXTRA_TRAIN))), PLANE_ASSUMPTIONS)
        self.assertLess(planar_alignment(fit, tuple(map(control, CHECKS))).rms, 1e-9)
        self.assertGreater(fit.normalized_condition, 1.)
        with self.assertRaisesRegex(GeometryError, "rank_deficient_controls"):
            fit_numpy(tuple(control((i, i)) for i in range(6)), PLANE_ASSUMPTIONS)
        measured = benchmark(numpy=True)["numpy_fit"]
        self.assertEqual(measured["training_controls"], 8)
        self.assertGreater(measured["alignment"]["rms"], .01)
        self.assertLess(measured["alignment"]["rms"], 1.)
        square_fit = fit_numpy(tuple(map(control, TRAIN)), PLANE_ASSUMPTIONS)
        self.assertLess(planar_alignment(square_fit, tuple(map(control, CHECKS))).rms, 1e-9)

    def test_optional_numpy_backend_missing_does_not_break_reference(self):
        controls = tuple(map(control, TRAIN))
        with patch("vjsmag.projection_math.import_module", side_effect=ModuleNotFoundError(name="numpy")):
            with self.assertRaisesRegex(RuntimeError, "optional_numpy_backend_unavailable"):
                fit_numpy(controls, PLANE_ASSUMPTIONS)
            self.assertEqual(fit_reference(controls, PLANE_ASSUMPTIONS).solver, "exact_four_point")


class OpticsAndSurfaceTests(unittest.TestCase):
    def test_throw_aspect_density_and_uncertainty(self):
        raster = Raster(1920, 1080, Fraction(1))
        d = Measurement(10., .02, "surveyed fixture axial distance")
        w = Measurement(5., .03, "synthetic active width")
        ratio = measured_throw_ratio(d, w)
        self.assertAlmostEqual(ratio.value, 2.)
        self.assertAlmostEqual(ratio.sigma, hypot(.004, .012))
        result = throw_plan(d, Measurement(2., .01, "fixture lens ratio"), raster)
        self.assertEqual(result.display_aspect, Fraction(16, 9))
        self.assertEqual(result.width.value, 5.)
        self.assertAlmostEqual(result.width.sigma, hypot(.01, .025))
        self.assertEqual(result.height.value, 2.8125)
        self.assertAlmostEqual(result.density_x.value, 384.)
        self.assertAlmostEqual(result.density_y.value, 384.)
        self.assertAlmostEqual(result.density_x.sigma, 384 * hypot(.01, .025) / 5)
        self.assertEqual(Raster(720, 576, Fraction(16, 15)).display_aspect, Fraction(4, 3))
        with self.assertRaisesRegex(GeometryError, "positive_extent_required"):
            throw_plan(d, Measurement(0., .01, "invalid ratio"), raster)

    def test_rigid_pose_and_camera_projector_uncertainty(self):
        rotation = ((0., -1., 0.), (1., 0., 0.), (0., 0., 1.))
        shift = Rigid("scene", "rotated", rotation, (1., 2., 3.))
        p = (1., 2., 3.)
        self.assertEqual(shift.point(p), (-1., 3., 6.))
        self.assertEqual(shift.inverse().point(shift.point(p)), p)
        next_frame = Rigid("rotated", "final", IDENTITY, (1., 0., 0.))
        self.assertEqual(shift.then(next_frame).point(p), (0., 3., 6.))
        with self.assertRaisesRegex(GeometryError, "metric_transform_frame_mismatch"):
            next_frame.then(shift)
        with self.assertRaisesRegex(GeometryError, "proper_orthonormal"):
            Rigid("world", "mirror", ((-1., 0., 0.), *IDENTITY[1:]), (0., 0., 0.))
        camera = replace(CAMERA, intrinsics=replace(CAMERA.intrinsics, fx_px=600., fy_px=400., skew_px=20.,
                                                    cx_px=440., cy_px=285.))
        projected = camera.project(WorldPoint("fixture-world", (1., 2., 4.), (.01, .02, .03)))
        self.assertEqual(projected.pixel.xy, (600., 485.))
        expected_u = sqrt((150. * .01)**2 + (5. * .02)**2 + (40. * .03)**2 + .25**2)
        self.assertAlmostEqual(projected.standard_uncertainty_px[0], expected_u)
        centre = camera.ray(projected.pixel)
        self.assertEqual(centre.origin_m, (0., 0., 0.))
        self.assertAlmostEqual(centre.direction[0] / centre.direction[2], .25)
        self.assertAlmostEqual(centre.direction[1] / centre.direction[2], .5)
        manual_shift = lens_shift(camera)
        self.assertAlmostEqual(manual_shift.horizontal.value, .05)
        self.assertAlmostEqual(manual_shift.vertical.value, -.025)
        self.assertEqual(manual_shift.horizontal.sigma, .25 / 800)
        with self.assertRaisesRegex(GeometryError, "point_behind"):
            camera.project(WorldPoint("fixture-world", (1., 1., -1.), (0., 0., 0.)))
        with self.assertRaisesRegex(GeometryError, "world_coordinate_frame_mismatch"):
            camera.project(WorldPoint("unknown-world", (1., 1., 1.), (0., 0., 0.)))
        with self.assertRaisesRegex(GeometryError, "documented_optical_setup_required"):
            replace(camera, calibration=None)

    def test_independent_heldout_optical_alignment(self):
        measured = OpticalCheck(WorldPoint("fixture-world", (1.5, -.25, 8.), (.01, .01, .01)),
                                Point2(CAMERA.pixel_frame, (553., 279.)), (.3, .3))
        score = optical_alignment(CAMERA, (measured,))
        self.assertAlmostEqual(score.rms, 5.)
        self.assertAlmostEqual(score.maximum, 5.)
        self.assertGreater(score.conditional_pick_rms, 1.)
        self.assertEqual(score.basis, "declared_independent_optical_check")

    def test_planar_and_curved_intersections_without_live_calibration(self):
        p = FLAT.point((.75, .25))
        self.assertEqual(p.xyz_m, (2., -1., 6.))
        ray = CAMERA.ray(CAMERA.project(p).pixel)
        distance = FLAT.intersect(ray)
        self.assertAlmostEqual(distance, hypot(2., -1., 6.))
        self.assertIsNone(FLAT.intersect(Ray("fixture-world", (0., 0., 0.), (1., 0., 0.))))
        with self.assertRaisesRegex(GeometryError, "surface_ray_frame_mismatch"):
            FLAT.intersect(Ray("another-scene", (0., 0., 0.), (0., 0., 1.)))
        cylinder = CURVE.point((.25, .25))
        for actual, expected in zip(cylinder.xyz_m, (1.5, -.75, 8 - 1.5 * sqrt(3))):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(CURVE.area_m2, 6 * pi)
        self.assertLess(CURVE.chord_error_m(32), CURVE.chord_error_m(16))
        with self.assertRaisesRegex(GeometryError, "invalid_cylinder_angle_range"):
            replace(CURVE, sweep_rad=7.)
        with self.assertRaisesRegex(GeometryError, "outside_unit_square"):
            CURVE.point((1.1, 0.5))

    def test_overlap_warp_feather_and_drive_headroom(self):
        sample = warp(FLAT, FLAT_PROJECTORS, (.5, .5))
        for item, x in zip(sample.targets, (Fraction(1600, 3), Fraction(800, 3))):
            self.assertAlmostEqual(item.pixel.pixel.xy[0], x)
            self.assertAlmostEqual(item.pixel.pixel.xy[1], 300.)
        self.assertEqual([item.weight for item in sample.targets], [.5, .5])
        self.assertTrue(all(item.visibility is Visibility.VISIBLE for item in sample.targets))
        self.assertEqual(sample.targets[0].drive.value, .5)
        self.assertEqual(sample.targets[0].drive.sigma, .015)
        estimate = coverage(FLAT, FLAT_PROJECTORS, 8)
        self.assertEqual(estimate.refined.surface_m2, 32.)
        self.assertEqual(estimate.refined.overlap_m2, 16.)
        self.assertEqual(estimate.refined.per_projector_m2, (("left", 24.), ("right", 24.)))
        self.assertEqual(estimate.uncovered_grid_delta_m2, 0.)
        self.assertEqual(estimate.surface_reference, FLAT.reference)
        self.assertEqual(estimate.projector_calibrations[0], ("left", FLAT_PROJECTORS[0].optics.calibration))
        darker = tuple(replace(p, blend=replace(p.blend, response=Measurement(.3, .02, "synthetic low light")))
                       for p in FLAT_PROJECTORS)
        reduced = warp(FLAT, darker, (.5, .5))
        self.assertTrue(all(item.drive_exceeds_range and item.drive.value > 1 for item in reduced.targets))
        with self.assertRaisesRegex(GeometryError, "blend_region_outside_projector_raster"):
            replace(FLAT_PROJECTORS[0], blend=BlendRegion(0, 0, 801, 600, 1, 1, Measurement(1, 0, "fixture")))

    def test_surface_density_matches_analytic_centres_and_off_axis_finite_difference(self):
        for surface, depth in ((FLAT, 6), (CURVE, 5)):
            density = surface_density(CAMERA, surface, (.5, .5))
            for direction in (density.u, density.v):
                self.assertAlmostEqual(direction.value, 800 / depth)
                self.assertAlmostEqual(direction.sigma, 800 * surface.sigma_world_m[2] / depth**2)
        u, v, step_m = .3, .7, .0001
        step_u = step_m / (CURVE.radius_m * CURVE.sweep_rad)
        low = CAMERA.project(CURVE.point((u - step_u, v))).pixel.xy
        high = CAMERA.project(CURVE.point((u + step_u, v))).pixel.xy
        reference = hypot(*(b - a for a, b in zip(low, high))) / (2 * step_m)
        self.assertAlmostEqual(surface_density(CAMERA, CURVE, (u, v)).u.value, reference, places=6)

    def test_overlap_alignment_finds_shift_and_rejects_nonshared_marks(self):
        projectors = FLAT_PROJECTORS
        observations = (
            ProjectorObservation("left", Point2(projectors[0].optics.pixel_frame, (Fraction(1600, 3), 300)), (.5, .5)),
            ProjectorObservation("right", Point2(projectors[1].optics.pixel_frame, (Fraction(809, 3), 304)), (.5, .5)),
        )
        reference = "synthetic independent seam marks"
        report = seam_alignment(FLAT, projectors, (SeamCheck((.5, .5), observations),), reference)
        self.assertEqual(report.observation_reference, reference)
        left, right = report.projectors
        self.assertAlmostEqual(left[1].rms, 0)
        self.assertAlmostEqual(right[1].rms, 5)
        self.assertGreater(right[1].conditional_pick_rms, 1.)
        with self.assertRaisesRegex(GeometryError, "seam_check_outside_common_overlap"):
            seam_alignment(FLAT, projectors, (SeamCheck((.15, .5), observations),), reference)
        with self.assertRaisesRegex(GeometryError, "one_overlap_observation_per_projector_required"):
            seam_alignment(FLAT, projectors, (SeamCheck((.5, .5), observations[:1]),), reference)

    def test_blocker_and_curved_self_occlusion_are_distinct_from_feathering(self):
        clear = warp(CURVE, CURVED_PROJECTORS, (.5, .5))
        shadow = warp(CURVE, CURVED_PROJECTORS, (.5, .5), BLOCKER)
        self.assertTrue(all(item.weight > 0 for item in clear.targets))
        self.assertEqual([item.visibility for item in shadow.targets], [Visibility.OCCLUDED, Visibility.VISIBLE])
        self.assertEqual([item.weight for item in shadow.targets], [0., 1.])
        full = replace(CURVE, start_rad=-pi, sweep_rad=2 * pi)
        probe = Projector("synthetic-straight", replace(CAMERA, role=OpticalRole.PROJECTOR), FLAT_PROJECTORS[0].blend)
        self.assertIs(warp(full, (probe,), (.5, .5)).targets[0].visibility, Visibility.OCCLUDED)
        with self.assertRaisesRegex(GeometryError, "occluder_scene_frame_mismatch"):
            warp(CURVE, CURVED_PROJECTORS, (.5, .5), (replace(BLOCKER[0], frame="other"),))
        with self.assertRaisesRegex(GeometryError, "degenerate_occluder"):
            Triangle("fixture-world", ((0., 0., 0.), (1., 1., 1.), (2., 2., 2.)))

    def test_synthetic_diagrams_are_reproducible_standalone_svg(self):
        folder = Path(__file__).parents[1] / "docs" / "figures" / "projection"
        for name, value in (("planar-homography.svg", planar_diagram()), ("curved-overlap.svg", curved_diagram())):
            with self.subTest(name=name):
                self.assertEqual((folder / name).read_text(encoding="utf-8"), value)
                root = ElementTree.fromstring(value)
                self.assertTrue(root.tag.endswith("svg"))
                self.assertNotIn("<script", value)
