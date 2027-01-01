"""Public synthetic inverse checks and four comparable photometric scenes."""

from dataclasses import asdict, replace
from datetime import date
from fractions import Fraction
import json

from .lineage import RevisionKey
from .projection_math import Raster
from .projection_optics import (
    Bounds, EvidenceBasis, Illumination, LensGeometry, LensSpecification, OpticalEvidence, ProjectorMode,
    Technology, assess_lens, dimensions_at_throw, distance_for_width,
)
from .projection_photometry import (
    ZERO, Ambient, Beam, ContrastMethod, ContrastObservation, Material, MaterialKind, Patch, Scene, Setup, Side,
    compare, illuminance_from_flux, illuminance_from_intensity,
)
from .signals import Reference


def key(name: str, revision: str = "r1") -> RevisionKey:
    return RevisionKey("synthetic-photometry", name, revision)


def evidence(locator: str) -> OpticalEvidence:
    return OpticalEvidence(Reference("urn:vjsmag:synthetic:photometry", "r1", locator), date(2026, 6, 1),
                           EvidenceBasis.SYNTHETIC, "Independent arithmetic fixture, no equipment measured")


MODE = ProjectorMode(key("projector"), Technology.LCD_3, Illumination.LED, "fixed fixture output",
                     key("lens"), evidence("Declared output mode"))
LENS = LensSpecification(MODE.lens, (MODE.projector,), LensGeometry.RECTIFIED, "Synthetic lens principal reference",
                         1.8, 2.2, 4., 12., evidence("Synthetic lens mode table"),
                         shift_x=Bounds(-.12, 0., .12), shift_y=Bounds(-.30, 0., .30),
                         shift_convention="Fractions of active width and height, positive right and down",
                         limitations=("Individual shift ranges at fixed zoom; combined limit unmodeled.",))
BLACK = ContrastObservation(MODE, ContrastMethod.STATIC_FULL_ON_OFF, Bounds.exact(100.1), Bounds.exact(.1),
                            True, True, "Dark static sequential fixture, lens and output fixed",
                            evidence("Synthetic white 100.1 and black 0.1 cd/m²"))
MATT = Material(key("matte"), MaterialKind.MATTE_SCREEN, Bounds.exact(.8), ZERO, evidence("Matte screen"))
REAR = Material(key("rear-screen"), MaterialKind.DIFFUSE_REAR, Bounds.exact(.15), Bounds.exact(.30),
                evidence("Diffusing rear screen"))
STONE = Material(key("stone"), MaterialKind.FACADE, Bounds(.32, .40, .48), ZERO, evidence("Facade sampling assumption"))


def ambient(front: Bounds, rear: Bounds = ZERO) -> Ambient:
    return Ambient(front, rear, evidence("Synthetic incident ambient light on each side"))


def beam(identifier: str, lx: Bounds, *, drive: Bounds = Bounds.exact(1), side: Side = Side.FRONT,
         black: ContrastObservation | None = BLACK) -> Beam:
    return Beam(identifier, MODE, side, lx, drive, evidence("Synthetic above-black incident field"), black)


def scenes() -> tuple[Scene, ...]:
    flood = illuminance_from_flux(Bounds.exact(3000), Bounds.exact(10), Bounds.exact(1))
    facade_lx = illuminance_from_intensity(Bounds.exact(12_000), Bounds.exact(10), Bounds.exact(.5))
    front = Scene("front", Setup.FRONT, "center viewer", MATT, (
        Patch("screen", 10., (beam("front", flood),), ambient(Bounds.exact(50))),
    ))
    rear = Scene("rear", Setup.REAR, "center viewer", REAR, (
        Patch("screen", 10., (beam("rear", flood, side=Side.REAR),), ambient(Bounds.exact(40), Bounds.exact(30))),
    ))
    architecture = Scene("facade", Setup.ARCHITECTURAL, "front of surveyed facade", STONE, (
        Patch("face", 5., (beam("facade", facade_lx, black=None),), ambient(Bounds(90., 100., 110.))),
    ))
    viewport = ambient(Bounds.exact(10))
    left = beam("left", Bounds.exact(125))
    right = beam("right", Bounds.exact(125))
    immersive = Scene("seam", Setup.IMMERSIVE, "center viewer", MATT, (
        Patch("single-left", 2., (left,), viewport),
        Patch("overlap", 1., (replace(left, drive=Bounds.exact(.5)), replace(right, drive=Bounds.exact(.5))), viewport),
        Patch("single-right", 1., (replace(right, incremental_incident_lx=Bounds.exact(100)),), viewport),
    ))
    return front, rear, architecture, immersive


def report() -> dict:
    raster = Raster(1920, 1080, Fraction(1))
    distance = Bounds(9.8, 10., 10.2)
    width = Bounds.exact(5)
    ratio = Bounds(1.9, 2., 2.1)
    return {
        "schema": 1, "origin": "synthetic_photometry_estimates",
        "dimensions": asdict(dimensions_at_throw(distance, ratio, raster)),
        "throw_distance_for_width_m": asdict(distance_for_width(width, ratio)),
        "lens_fit": asdict(assess_lens(MODE, LENS, distance, width)),
        "comparisons": [asdict(result) for result in compare(scenes())],
    }


def main() -> int:
    def encode(value: object) -> str:
        if type(value) is date:
            return value.isoformat()
        raise TypeError("invalid_photometry_fixture_value")

    print(json.dumps(report(), default=encode, sort_keys=True, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
