"""Bounded photometric planning for declared surfaces, light and viewing positions."""

from dataclasses import dataclass, field, replace
from enum import StrEnum
from math import isfinite, pi

from .lineage import RevisionKey, text
from .projection_math import GeometryError, finite
from .projection_optics import Bounds, OpticalEvidence, ProjectorMode, evidence_required
from .projection_scene import Visibility, WarpPoint
from .signals import Reference


ZERO = Bounds.exact(0)


def illuminance_from_flux(incremental_flux_lm: Bounds, active_area_m2: Bounds, optical_fraction: Bounds) -> Bounds:
    """Average lux from incremental lumens; apply only losses absent from the source flux."""
    return incremental_flux_lm.times(optical_fraction.within(0., 1.)).over(active_area_m2)


def illuminance_from_intensity(incremental_intensity_cd: Bounds, distance_m: Bounds, incidence_cosine: Bounds) -> Bounds:
    """Point-source lux using intensity in the surface direction and incidence against its normal."""
    distance_m.within(positive=True)
    return incremental_intensity_cd.times(incidence_cosine.within(0., 1.)).over(distance_m.times(distance_m))


class ContrastMethod(StrEnum):
    STATIC_FULL_ON_OFF = "static_sequential_full_on_full_off"
    CHECKERBOARD = "simultaneous_checkerboard"
    DYNAMIC_FULL_ON_OFF = "dynamic_sequential_full_on_full_off"


@dataclass(frozen=True)
class ContrastObservation:
    mode: ProjectorMode
    method: ContrastMethod
    white_cd_m2: Bounds
    black_cd_m2: Bounds
    dark_or_ambient_subtracted: bool
    fixed_light_and_optics: bool
    conditions: str
    evidence: OpticalEvidence

    def __post_init__(self) -> None:
        if (type(self.mode) is not ProjectorMode or type(self.method) is not ContrastMethod
                or type(self.dark_or_ambient_subtracted) is not bool or type(self.fixed_light_and_optics) is not bool):
            raise GeometryError("invalid_contrast_observation")
        self.white_cd_m2.within(positive=True)
        self.black_cd_m2.within()
        if self.white_cd_m2.low <= self.black_cd_m2.high:
            raise GeometryError("contrast_white_must_exceed_black")
        text(self.conditions, limit=256)
        evidence_required(self.evidence)

    @property
    def contrast(self) -> "ContrastRange | None":
        return _contrast(self.white_cd_m2, self.black_cd_m2)

    def leakage_per_increment(self, mode: ProjectorMode) -> Bounds:
        measured = self.mode
        if ((mode.projector, mode.technology, mode.illumination, mode.mode, mode.lens)
                != (measured.projector, measured.technology, measured.illumination, measured.mode, measured.lens)
                or self.method is not ContrastMethod.STATIC_FULL_ON_OFF
                or not self.dark_or_ambient_subtracted or not self.fixed_light_and_optics):
            raise GeometryError("black_model_requires_matching_static_dark_measurement")
        w, b = self.white_cd_m2, self.black_cd_m2
        return Bounds(b.low / (w.high - b.low), b.nominal / (w.nominal - b.nominal), b.high / (w.low - b.high))


def incremental_from_full_white(full_white: Bounds, mode: ProjectorMode, observation: ContrastObservation) -> Bounds:
    """Convert white including projector black to white-minus-black at the same path and mode."""
    return full_white.over(Bounds.exact(1).plus(observation.leakage_per_increment(mode)))


class Side(StrEnum):
    FRONT = "audience_side"
    REAR = "opposite_audience_side"


class MaterialKind(StrEnum):
    MATTE_SCREEN = "matte_screen"
    DIFFUSE_REAR = "diffuse_rear_screen"
    FACADE = "facade"
    DIRECTIONAL = "directional_screen"


@dataclass(frozen=True)
class AngularResponse:
    id: str
    side: Side
    incidence_setup: str
    viewing_setup: str
    coefficient_cd_m2_per_lx: Bounds
    evidence: OpticalEvidence

    def __post_init__(self) -> None:
        for value in (self.id, self.incidence_setup, self.viewing_setup):
            text(value, limit=128)
        if type(self.side) is not Side:
            raise GeometryError("invalid_screen_side")
        self.coefficient_cd_m2_per_lx.within()
        evidence_required(self.evidence)


@dataclass(frozen=True)
class Material:
    revision: RevisionKey
    kind: MaterialKind
    reflectance: Bounds | None
    transmittance: Bounds | None
    evidence: OpticalEvidence
    responses: tuple[AngularResponse, ...] = ()

    def __post_init__(self) -> None:
        if type(self.revision) is not RevisionKey or type(self.kind) is not MaterialKind:
            raise GeometryError("invalid_material_revision")
        evidence_required(self.evidence)
        for value in (self.reflectance, self.transmittance):
            if value is not None:
                value.within(0., 1.)
        if self.reflectance is not None and self.transmittance is not None:
            if self.reflectance.high + self.transmittance.high > 1 + 1e-12:
                raise GeometryError("material_energy_envelope_exceeds_unity")
        if type(self.responses) is not tuple or len(self.responses) > 32:
            raise GeometryError("too_many_directional_responses")
        if len({item.id for item in self.responses}) != len(self.responses):
            raise GeometryError("duplicate_directional_response")
        if (self.kind is MaterialKind.DIRECTIONAL) != bool(self.responses):
            raise GeometryError("directional_material_requires_geometry_specific_response")
        if self.kind is not MaterialKind.DIRECTIONAL and (self.reflectance is None or self.transmittance is None):
            raise GeometryError("diffuse_material_requires_reflection_and_transmission")


@dataclass(frozen=True)
class Ambient:
    front_lx: Bounds
    rear_lx: Bounds
    evidence: OpticalEvidence
    viewer_cd_m2: Bounds | None = None

    def __post_init__(self) -> None:
        self.front_lx.within()
        self.rear_lx.within()
        evidence_required(self.evidence)
        if self.viewer_cd_m2 is not None:
            self.viewer_cd_m2.within()
            if self.front_lx.high or self.rear_lx.high:
                raise GeometryError("choose_ambient_incident_or_viewer_luminance")


@dataclass(frozen=True)
class Beam:
    id: str
    mode: ProjectorMode
    side: Side
    incremental_incident_lx: Bounds
    drive: Bounds
    evidence: OpticalEvidence
    black: ContrastObservation | None = None
    response_id: str | None = None
    incidence_setup: str | None = None

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        if type(self.side) is not Side or type(self.mode) is not ProjectorMode:
            raise GeometryError("invalid_beam_side")
        self.incremental_incident_lx.within()
        self.drive.within(0., 1.)
        evidence_required(self.evidence)
        if (self.response_id is None) != (self.incidence_setup is None):
            raise GeometryError("directional_setup_and_response_required_together")
        if self.response_id is not None and self.incidence_setup is not None:
            text(self.response_id, limit=128)
            text(self.incidence_setup, limit=128)
        if self.black is not None:
            self.black.leakage_per_increment(self.mode)


@dataclass(frozen=True)
class Patch:
    id: str
    area_m2: float
    beams: tuple[Beam, ...]
    ambient: Ambient
    uncertain_edge: bool = False
    geometry_refs: tuple[Reference, ...] = ()

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        if finite(self.area_m2) <= 0 or type(self.uncertain_edge) is not bool:
            raise GeometryError("invalid_patch_area_or_edge")
        if type(self.beams) is not tuple or len(self.beams) > 8 or len({beam.id for beam in self.beams}) != len(self.beams):
            raise GeometryError("invalid_patch_projector_inventory")
        if type(self.geometry_refs) is not tuple or len(self.geometry_refs) > 9 or any(
            type(ref) is not Reference for ref in self.geometry_refs
        ):
            raise GeometryError("invalid_patch_geometry_references")


def patch_from_warp(identifier: str, area_m2: float, sample: WarpPoint, beams: tuple[Beam, ...], ambient: Ambient,
                    surface_reference: Reference) -> Patch:
    """Use geometric visibility and an explicit photometric drive, preserving digital-mask black."""
    fields = {beam.id: beam for beam in beams}
    if len(fields) != len(beams) or fields.keys() != {target.projector for target in sample.targets}:
        raise GeometryError("warp_light_inventory_mismatch")
    visible = []
    refs = {surface_reference}
    for target in sample.targets:
        if target.pixel is not None:
            source = target.pixel.calibration
            refs.add(Reference(source.reference, source.revision, source.locator))
        beam = fields[target.projector]
        if target.visibility is Visibility.VISIBLE:
            visible.append(beam)
        elif target.visibility is Visibility.MASKED:
            visible.append(replace(beam, drive=ZERO))
    return Patch(identifier, area_m2, tuple(visible), ambient, any(target.near_mask_edge for target in sample.targets),
                 tuple(sorted(refs)))


class Setup(StrEnum):
    FRONT = "front_projection"
    REAR = "rear_projection"
    ARCHITECTURAL = "architectural_mapping"
    IMMERSIVE = "immersive_multi_projector"


@dataclass(frozen=True)
class Scene:
    id: str
    setup: Setup
    viewing_setup: str
    material: Material
    patches: tuple[Patch, ...]

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        text(self.viewing_setup, limit=128)
        if type(self.setup) is not Setup or type(self.patches) is not tuple or not 1 <= len(self.patches) <= 4096:
            raise GeometryError("invalid_photometric_scene")
        if len({item.id for item in self.patches}) != len(self.patches):
            raise GeometryError("duplicate_photometric_patch")


@dataclass(frozen=True)
class ContrastRange:
    low: float
    nominal: float | None
    high: float | None


@dataclass(frozen=True)
class PatchEstimate:
    id: str
    area_m2: float
    footprints: tuple[str, ...]
    uncertain_edge: bool
    incremental_signal_cd_m2: Bounds
    ambient_cd_m2: Bounds
    projector_black_cd_m2: Bounds | None
    apparent_white_cd_m2: Bounds | None
    apparent_black_cd_m2: Bounds | None
    apparent_contrast: ContrastRange | None
    geometry_refs: tuple[Reference, ...]


@dataclass(frozen=True)
class Uniformity:
    sample_count: int
    area_weighted_mean_cd_m2: Bounds
    minimum_cd_m2: Bounds
    maximum_cd_m2: Bounds
    min_to_max: Bounds | None


@dataclass(frozen=True)
class SceneEstimate:
    id: str
    setup: Setup
    viewing_setup: str
    material: RevisionKey
    area_m2: float
    overlap_m2: float
    uncovered_m2: float
    uncertain_edge_m2: float
    signal_uniformity: Uniformity
    white_uniformity: Uniformity | None
    patches: tuple[PatchEstimate, ...]
    projector_modes: tuple[tuple[str, ProjectorMode], ...]
    evidence: tuple[OpticalEvidence, ...]
    assumptions: tuple[str, ...] = (
        "Photometric planning estimates at the declared viewer position. Fields add in linear photometric units.",
        "Incremental signal starts above projector black. Digital drive changes only that signal.",
        "Screen and ambient terms describe the same sampled patches. No interreflection or optical scatter is inferred.",
        "Interval endpoints are propagated input envelopes. Patch areas and optical visibility are held nominal.",
        "Uniformity uses the supplied spatial samples and covers the total declared area, including uncovered patches.",
    )
    status: str = field(default="estimated_from_declared_inputs", init=False)


def _sum(items: list[Bounds]) -> Bounds:
    return Bounds(sum(x.low for x in items), sum(x.nominal for x in items), sum(x.high for x in items))


def _contrast(signal: Bounds, floor: Bounds, *, increment: bool = False) -> ContrastRange | None:
    def ratio(value: float, base: float) -> float | None:
        result = float(increment) + value / base if base else None
        return result if result is not None and isfinite(result) else None

    low = ratio(signal.low, floor.high)
    if low is None:
        return None
    return ContrastRange(low, ratio(signal.nominal, floor.nominal), ratio(signal.high, floor.low))


def _ambient(material: Material, ambient: Ambient) -> Bounds:
    if ambient.viewer_cd_m2 is not None:
        return ambient.viewer_cd_m2
    if material.kind is MaterialKind.DIRECTIONAL:
        if ambient.front_lx.high or ambient.rear_lx.high:
            raise GeometryError("directional_ambient_requires_viewer_luminance")
        return ZERO
    assert material.reflectance is not None and material.transmittance is not None
    return ambient.front_lx.times(material.reflectance).plus(ambient.rear_lx.times(material.transmittance)).over(Bounds.exact(pi))


def _response(scene: Scene, beam: Beam) -> tuple[Bounds, OpticalEvidence | None]:
    side = Side.REAR if scene.setup is Setup.REAR else Side.FRONT
    if scene.setup is not Setup.IMMERSIVE and beam.side is not side:
        raise GeometryError("beam_side_conflicts_with_projection_setup")
    material = scene.material
    if material.kind is MaterialKind.DIRECTIONAL:
        match = next((response for response in material.responses if response.id == beam.response_id), None)
        if match is None or (match.side, match.incidence_setup, match.viewing_setup) != (
            beam.side, beam.incidence_setup, scene.viewing_setup,
        ):
            raise GeometryError("directional_response_setup_mismatch")
        return match.coefficient_cd_m2_per_lx, match.evidence
    if beam.response_id is not None:
        raise GeometryError("unexpected_directional_response")
    factor = material.reflectance if beam.side is Side.FRONT else material.transmittance
    assert factor is not None
    return factor.over(Bounds.exact(pi)), None


def _patch(scene: Scene, patch: Patch, evidence: list[OpticalEvidence]) -> PatchEstimate:
    ambient = _ambient(scene.material, patch.ambient)
    signal, floors = [], []
    unknown_floor = False
    for beam in sorted(patch.beams, key=lambda item: item.id):
        response, reference = _response(scene, beam)
        evidence.extend((beam.mode.evidence, beam.evidence))
        if reference is not None:
            evidence.append(reference)
        light = beam.incremental_incident_lx.times(response)
        signal.append(light.times(beam.drive))
        if beam.black is not None:
            floors.append(light.times(beam.black.leakage_per_increment(beam.mode)))
            evidence.append(beam.black.evidence)
        elif light.high:
            unknown_floor = True
    increment = _sum(signal)
    projected_black = None if unknown_floor else _sum(floors)
    black = ambient.plus(projected_black) if projected_black is not None else None
    white = increment.plus(black) if black is not None else None
    contrast = _contrast(increment, black, increment=True) if black is not None else None
    return PatchEstimate(patch.id, patch.area_m2, tuple(sorted(beam.id for beam in patch.beams)), patch.uncertain_edge,
                         increment, ambient, projected_black, white, black, contrast, patch.geometry_refs)


def _uniformity(samples: list[tuple[Bounds, float]], total_area: float) -> Uniformity:
    quantities = [value for value, _ in samples]
    averages = _sum([value.times(Bounds.exact(area / total_area)) for value, area in samples])
    low = Bounds(min(x.low for x in quantities), min(x.nominal for x in quantities), min(x.high for x in quantities))
    high = Bounds(max(x.low for x in quantities), max(x.nominal for x in quantities), max(x.high for x in quantities))
    ratio = None
    if len(samples) >= 2 and high.nominal > 0:
        ratio = Bounds(
            low.low / high.high, low.nominal / high.nominal, min(1., low.high / high.low) if high.low else 1.,
        )
    return Uniformity(len(samples), averages, low, high, ratio)


def estimate(scene: Scene) -> SceneEstimate:
    evidence = [scene.material.evidence]
    modes: dict[str, ProjectorMode] = {}
    patches = []
    for patch in sorted(scene.patches, key=lambda item: item.id):
        evidence.append(patch.ambient.evidence)
        for beam in patch.beams:
            if modes.setdefault(beam.id, beam.mode) != beam.mode:
                raise GeometryError("projector_mode_changes_across_scene")
        patches.append(_patch(scene, patch, evidence))
    total = sum(patch.area_m2 for patch in patches)
    signal = _uniformity([(patch.incremental_signal_cd_m2, patch.area_m2) for patch in patches], total)
    white_samples = [(patch.apparent_white_cd_m2, patch.area_m2) for patch in patches if patch.apparent_white_cd_m2 is not None]
    white = _uniformity(white_samples, total) if len(white_samples) == len(patches) else None
    return SceneEstimate(scene.id, scene.setup, scene.viewing_setup, scene.material.revision, total,
                         sum(patch.area_m2 for patch in patches if len(patch.footprints) > 1),
                         sum(patch.area_m2 for patch in patches if not patch.footprints),
                         sum(patch.area_m2 for patch in patches if patch.uncertain_edge),
                         signal, white, tuple(patches), tuple(sorted(modes.items())), tuple(dict.fromkeys(evidence)))


def compare(scenes: tuple[Scene, ...]) -> tuple[SceneEstimate, ...]:
    """Compute each declared viewing setup independently in the same SI units."""
    if type(scenes) is not tuple or not 1 <= len(scenes) <= 8 or len({scene.id for scene in scenes}) != len(scenes):
        raise GeometryError("invalid_photometry_comparison")
    return tuple(estimate(scene) for scene in scenes)
