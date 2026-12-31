from dataclasses import replace
from fractions import Fraction
from math import pi

import pytest

from vjsmag.photometry_fixtures import BLACK, LENS, MATT, MODE, ambient, beam, evidence, key, report, scenes
from vjsmag.projection_fixtures import FLAT, FLAT_PROJECTORS
from vjsmag.projection_math import GeometryError, Raster
from vjsmag.projection_optics import (
    Bounds, EvidenceBasis, Fit, LensGeometry, assess_lens, dimensions_at_throw, distance_for_width, ratio_for_width,
)
from vjsmag.projection_photometry import (
    ZERO, Ambient, AngularResponse, ContrastMethod, Material, MaterialKind, Patch, Scene, Setup, Side, compare, estimate,
    illuminance_from_flux, illuminance_from_intensity, incremental_from_full_white, patch_from_warp,
)
from vjsmag.projection_scene import Visibility, warp
from vjsmag.signals import Reference


def values(bounds):
    return bounds.low, bounds.nominal, bounds.high


def test_independent_rectified_throw_image_area_and_non_square_pixel_ratio():
    raster = Raster(1920, 1080, Fraction(1))
    dims = dimensions_at_throw(Bounds(9.8, 10, 10.2), Bounds(1.9, 2, 2.1), raster)
    widths = (14 / 3, 5, 102 / 19)
    assert values(dims.width_m) == pytest.approx(widths)
    assert values(dims.height_m) == pytest.approx(tuple(w * 9 / 16 for w in widths))
    assert values(dims.active_area_m2) == pytest.approx(tuple(w ** 2 * 9 / 16 for w in widths))
    assert values(distance_for_width(Bounds(4, 5, 6), Bounds(1.5, 2, 2.5))) == (6, 10, 15)
    assert values(ratio_for_width(Bounds.exact(9), Bounds(4, 4.5, 5))) == (1.8, 2, 2.25)
    anamorphic = Raster(720, 576, Fraction(64, 45))
    assert dimensions_at_throw(Bounds.exact(8), Bounds.exact(2), anamorphic).height_m.nominal == pytest.approx(2.25)


def test_lens_fit_reports_declared_ranges_firmware_pin_and_folded_geometry():
    result = assess_lens(MODE, LENS, Bounds(9, 10, 11), Bounds.exact(5))
    assert (result.throw, result.focus, result.evidence) == (Fit.WITHIN, Fit.WITHIN, LENS.evidence)
    assert assess_lens(MODE, LENS, Bounds(8, 9.5, 11), Bounds.exact(5)).throw is Fit.OVERLAPS
    assert assess_lens(MODE, LENS, Bounds.exact(13), Bounds.exact(5)).focus is Fit.OUTSIDE
    assert assess_lens(replace(MODE, projector=key("projector", "r2")), LENS, Bounds.exact(10), Bounds.exact(5)).throw is Fit.UNKNOWN
    folded = assess_lens(MODE, replace(LENS, geometry=LensGeometry.FOLDED), Bounds.exact(10), Bounds.exact(5))
    assert folded.throw is Fit.UNKNOWN and folded.throw_ratio_m_per_m is None
    with pytest.raises(GeometryError, match="lens_shift_convention_required"):
        replace(LENS, shift_convention=None)


def test_flux_and_directional_intensity_match_independent_photometric_arithmetic():
    value = illuminance_from_flux(Bounds(2700, 3000, 3300), Bounds(9, 10, 11), Bounds(.8, .9, 1))
    assert values(value) == pytest.approx((2160 / 11, 270, 1100 / 3))
    value = illuminance_from_intensity(Bounds(900, 1000, 1100), Bounds(4, 5, 6), Bounds(.4, .5, .6))
    assert values(value) == pytest.approx((10, 20, 41.25))
    assert illuminance_from_intensity(Bounds.exact(2000), Bounds.exact(3), ZERO) == ZERO


def test_front_and_rear_use_distinct_optical_paths_and_count_ambient_once():
    front, rear, _, _ = compare(scenes())
    f, = front.patches
    r, = rear.patches
    assert f.incremental_signal_cd_m2.nominal == pytest.approx(240 / pi)
    assert f.ambient_cd_m2.nominal == pytest.approx(40 / pi)
    assert f.projector_black_cd_m2.nominal == pytest.approx(.24 / pi)
    assert f.apparent_white_cd_m2.nominal == pytest.approx(280.24 / pi)
    assert f.apparent_contrast.nominal == pytest.approx(280.24 / 40.24)
    assert r.incremental_signal_cd_m2.nominal == pytest.approx(90 / pi)
    assert r.ambient_cd_m2.nominal == pytest.approx((6 + 9) / pi)
    assert r.apparent_contrast.nominal == pytest.approx(105.09 / 15.09)
    assert front.signal_uniformity.sample_count == 1 and front.signal_uniformity.min_to_max is None
    assert f.footprints == ("front",) and front.status == "estimated_from_declared_inputs"


def test_facade_uncertainty_stays_separate_from_unavailable_black_estimate():
    facade = estimate(scenes()[2])
    patch, = facade.patches
    # 12,000 cd at 10 m and 60 degrees yields 60 lx; multiply by the three reflectance bounds.
    assert values(patch.incremental_signal_cd_m2) == pytest.approx((19.2 / pi, 24 / pi, 28.8 / pi))
    assert values(patch.ambient_cd_m2) == pytest.approx((28.8 / pi, 40 / pi, 52.8 / pi))
    assert patch.apparent_white_cd_m2 is None and patch.apparent_contrast is None and facade.white_uniformity is None


def test_overlap_sums_net_light_and_retains_black_leakage_from_both_projectors():
    scene = scenes()[3]
    result = estimate(scene)
    seam, left, right = result.patches
    assert result.area_m2 == 4 and result.overlap_m2 == 1 and result.uncovered_m2 == 0
    assert seam.incremental_signal_cd_m2.nominal == pytest.approx(100 / pi)
    assert seam.projector_black_cd_m2.nominal == pytest.approx(.2 / pi)
    assert left.projector_black_cd_m2.nominal == pytest.approx(.1 / pi)
    assert seam.apparent_contrast.nominal < left.apparent_contrast.nominal
    assert result.signal_uniformity.area_weighted_mean_cd_m2.nominal == pytest.approx(95 / pi)
    assert result.signal_uniformity.min_to_max.nominal == pytest.approx(.8)
    gap = Patch("uncovered", 1., (), ambient(Bounds.exact(10)), uncertain_edge=True)
    survey = estimate(replace(scene, patches=(gap, right_patch := scene.patches[-1])))
    assert survey.uncovered_m2 == survey.uncertain_edge_m2 == 1
    assert survey.signal_uniformity.min_to_max == ZERO
    assert survey.signal_uniformity.area_weighted_mean_cd_m2.nominal == pytest.approx(40 / pi)
    assert right.id == right_patch.id


def test_geometry_adapter_keeps_digital_mask_black_and_preserves_locator():
    first, second = FLAT_PROJECTORS
    cropped = replace(first, blend=replace(first.blend, right=250.))
    geometry = warp(FLAT, (cropped, second), (.5, .5))
    assert tuple(target.visibility for target in geometry.targets) == (Visibility.MASKED, Visibility.VISIBLE)
    fields = (beam("left", Bounds.exact(125)), beam("right", Bounds.exact(125)))
    source = Reference("urn:fixture:survey", "r2", "Planar sample 1")
    room = ambient(Bounds.exact(10))
    patch = patch_from_warp("mapped", 1., geometry, fields, room, source)
    result = estimate(Scene("overlap", Setup.IMMERSIVE, "center", MATT, (patch,)))
    p, = result.patches
    assert p.incremental_signal_cd_m2.nominal == pytest.approx(100 / pi)
    assert p.projector_black_cd_m2.nominal == pytest.approx(.2 / pi)
    assert p.footprints == ("left", "right") and source in p.geometry_refs
    assert len(p.geometry_refs) >= 2
    with pytest.raises(GeometryError, match="warp_light_inventory_mismatch"):
        patch_from_warp("loose", 1., geometry, fields[:1], room, source)


def test_directional_material_requires_exact_view_and_incidence_and_explicit_ambient():
    response = AngularResponse("view1", Side.REAR, "45 degrees rear", "center", Bounds.exact(.6), evidence("Known setting"))
    material = Material(key("directional"), MaterialKind.DIRECTIONAL, Bounds.exact(.2), Bounds.exact(.3),
                        evidence("Directional screen"), (response,))
    ray = replace(beam("rear", Bounds.exact(100), side=Side.REAR), response_id="view1", incidence_setup="45 degrees rear")
    room = Ambient(ZERO, ZERO, evidence("Ambient at eye"), viewer_cd_m2=Bounds.exact(4))
    scene = Scene("rear", Setup.REAR, "center", material, (Patch("patch", 2., (ray,), room),))
    result, = estimate(scene).patches
    assert result.incremental_signal_cd_m2.nominal == 60 and result.ambient_cd_m2.nominal == 4
    with pytest.raises(GeometryError, match="directional_response_setup_mismatch"):
        estimate(replace(scene, viewing_setup="off axis"))
    with pytest.raises(GeometryError, match="directional_ambient_requires_viewer_luminance"):
        estimate(replace(scene, patches=(replace(scene.patches[0], ambient=ambient(Bounds.exact(20))),)))


def test_contrast_methods_remain_separate_and_zero_floor_has_no_finite_limit():
    assert BLACK.contrast.nominal == pytest.approx(1001)
    assert incremental_from_full_white(Bounds.exact(100.1), MODE, BLACK).nominal == pytest.approx(100)
    for invalid in (
        replace(BLACK, method=ContrastMethod.CHECKERBOARD), replace(BLACK, method=ContrastMethod.DYNAMIC_FULL_ON_OFF),
        replace(BLACK, fixed_light_and_optics=False), replace(BLACK, dark_or_ambient_subtracted=False),
        replace(BLACK, mode=replace(MODE, lens=key("lens", "r2"))),
    ):
        with pytest.raises(GeometryError, match="matching_static_dark_measurement"):
            invalid.leakage_per_increment(MODE)
    limit = replace(BLACK, black_cd_m2=Bounds(0., .1, .2))
    assert limit.contrast.low == pytest.approx(500.5) and limit.contrast.high is None
    field = beam("front", Bounds.exact(100), black=limit)
    p, = estimate(Scene("low-floor", Setup.FRONT, "center", MATT, (Patch("dark", 1., (field,), ambient(ZERO)),))).patches
    assert p.apparent_contrast.high is None
    assert replace(BLACK, black_cd_m2=ZERO).contrast is None


def test_synthetic_reports_are_repeatable_and_invalid_inputs_are_rejected():
    assert report() == report()
    with pytest.raises(GeometryError):
        Bounds(2, 1, 3)
    with pytest.raises(GeometryError):
        Bounds.exact(float("nan"))
    with pytest.raises(GeometryError):
        illuminance_from_intensity(Bounds.exact(100), ZERO, Bounds.exact(.8))
    with pytest.raises(GeometryError):
        illuminance_from_flux(Bounds.exact(800), Bounds.exact(10), Bounds.exact(1.2))
    with pytest.raises(GeometryError, match="material_energy_envelope_exceeds_unity"):
        replace(MATT, transmittance=Bounds.exact(.5))
    with pytest.raises(GeometryError, match="choose_ambient"):
        Ambient(Bounds.exact(1), ZERO, evidence("Ambient"), Bounds.exact(.2))
    front = scenes()[0]
    with pytest.raises(GeometryError, match="beam_side_conflicts"):
        estimate(replace(front, setup=Setup.REAR))


def test_documented_specs_and_caller_measurements_pin_the_exact_snapshot():
    raw = evidence("Local private source locator")
    for basis in (EvidenceBasis.DOCUMENTED, EvidenceBasis.MEASURED):
        with pytest.raises(GeometryError, match="snapshot_digest_required"):
            replace(raw, basis=basis)
        bound = replace(raw, basis=basis, snapshot_sha256="b" * 64)
        assert bound.reference == raw.reference and bound.snapshot_sha256 == "b" * 64
        with pytest.raises(GeometryError, match="invalid_optical_snapshot_digest"):
            replace(bound, snapshot_sha256="synthetic unpinned reference")
