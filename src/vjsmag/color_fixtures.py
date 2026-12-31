"""Synthetic color workflow manifests, display records and numeric reference cases."""

import argparse
from dataclasses import asdict, dataclass, replace
from datetime import date
from fractions import Fraction
import json

from .color_display import Capability, DisplayIdentity, Measurement, Patch, assess_display
from .color_image import (
    DurationRounding, Extent, FilterDomain, LutKind, LutTable, Plane, Resample, plan_cadence, scale_rgb, subsample_chroma,
)
from .color_math import (
    Adaptation, GamutPolicy, RGBEncoding, Referent, RenderIntent, Rendering, Scale, Space, Transfer, convert_rgb,
    decode_transfer, encode_transfer, gamut_map,
)
from .color_pipeline import (
    Basis, LutPin, Operation, Picture, PipelinePin, Provenance, Stage, System, TagRecord, Workflow, audit_workflow,
)
from .color_signal import (
    Components, DigitalRange, Excursions, HDRMetadata, SampleType, SignalEncoding, SignalTags, Siting, audit_metadata,
    pack_codes, unpack_codes, ycbcr_to_rgb,
)
from .evidence import stable_id
from .lineage import RevisionKey
from .signal_budget import Sampling

DISPLAY_SRGB = RGBEncoding(Space.BT709, Transfer.SRGB, Referent.DISPLAY, Scale.RELATIVE)
DISPLAY_GAMMA24 = RGBEncoding(Space.BT709, Transfer.GAMMA24, Referent.DISPLAY, Scale.RELATIVE)
SCENE_709 = RGBEncoding(Space.BT709, Transfer.LINEAR, Referent.SCENE, Scale.RELATIVE)
SCENE_AP1 = RGBEncoding(Space.AP1, Transfer.LINEAR, Referent.SCENE, Scale.RELATIVE)
DISPLAY_PQ = RGBEncoding(Space.BT2020, Transfer.PQ, Referent.DISPLAY, Scale.NITS)
FORMAT_709 = SignalEncoding(DISPLAY_SRGB, Components.RGB, Sampling.RGB, 8, SampleType.INTEGER, DigitalRange.FULL)
FORMAT_PQ = SignalEncoding(DISPLAY_PQ, Components.BT2020, Sampling.YUV_420, 10, SampleType.INTEGER, DigitalRange.LIMITED, Siting.CENTER)
MASTERING = HDRMetadata(1000., .005, 650., 180.)
UHD = Picture(3840, 2160, 24_000, 1001)
LED = Picture(1920, 1080, 60_000, 1001)
PROJECTOR = Picture(1920, 1080, 60, 1)


def revision(identifier: str) -> RevisionKey:
    return RevisionKey("synthetic-color", identifier, "r1")


def source(identifier: str) -> Provenance:
    return Provenance(Basis.SYNTHETIC, revision(identifier), f"urn:synthetic:color:{identifier}", "fixture declaration",
                      stable_id("synthetic-color-fixture", identifier))


def _record(name: str, encoding: SignalEncoding, picture: Picture, hdr: HDRMetadata | None = None) -> TagRecord:
    return TagRecord(SignalTags.from_encoding(encoding, hdr), picture, source(name))


def _float_rgb(encoding: RGBEncoding) -> SignalEncoding:
    return SignalEncoding(encoding, Components.RGB, Sampling.RGB, 32, SampleType.FLOAT, DigitalRange.FULL)


def example_table() -> LutTable:
    return LutTable(LutKind.ONE_D, 3, (0., 0., 0.), (1., 1., 1.),
                    ((0., 0., 0.), (.5, .47, .45), (1., 1., .98)), DISPLAY_GAMMA24, DISPLAY_GAMMA24)


def camera_workflow() -> Workflow:
    camera = SignalEncoding(RGBEncoding(Space.BT709, Transfer.BT709_OETF, Referent.SCENE, Scale.RELATIVE),
                            Components.BT709, Sampling.YUV_422, 10, SampleType.INTEGER, DigitalRange.LIMITED, Siting.CENTER)
    footage = _record("camera-codes", camera, UHD)
    decoded = _record("camera-linear", _float_rgb(SCENE_709), UHD)
    working = _record("post-ap1-working", _float_rgb(SCENE_AP1), UHD)
    review = _record("post-sdr-review", _float_rgb(DISPLAY_SRGB), UHD)
    pin = PipelinePin(System.ACES, "1.3", source("synthetic-aces-config"), "fixture-config-r1", "scene working space reference")
    return Workflow(revision("camera-to-post"), "Camera capture to post-production", (
        Stage("decode-camera", Operation.DECODE, footage, decoded, "Decode range, reconstruct centered chroma, apply matrix and inverse OETF."),
        Stage("post-working", Operation.CONVERT, decoded, working, "Convert linear BT.709 to AP1 with explicit Bradford adaptation.", pin),
        Stage("sdr-review", Operation.RENDER, working, review, "Apply a synthetic scene scale and gamut policy for offline review."),
    ))


def led_workflow() -> Workflow:
    playback = _record("playback-file", FORMAT_PQ, LED, MASTERING)
    output = _record("playback-output", replace(FORMAT_PQ, matrix=Components.RGB, sampling=Sampling.RGB,
                                                 chroma_siting=None, digital_range=DigitalRange.FULL), LED, MASTERING)
    ingest = replace(output, source=source("led-ingest-observation"))
    return Workflow(revision("playback-to-led"), "Video playback to LED processor", (
        Stage("output-pack", Operation.PACK, playback, output, "Reconstruct centered chroma and translate limited YCbCr to full RGB."),
        Stage("processor-ingest", Operation.HANDOFF, output, ingest, "Check observed PQ, primaries, full range and mastering fields."),
    ))


def projector_workflow() -> Workflow:
    shader = _record("shader-render", _float_rgb(SCENE_709), Picture(960, 540, 60, 1))
    canvas = _record("shader-canvas", _float_rgb(SCENE_709), PROJECTOR)
    preview = _record("projector-reference-view", _float_rgb(DISPLAY_GAMMA24), PROJECTOR)
    graded = replace(preview, source=source("projector-reference-look"))
    link = _record("projector-link", replace(FORMAT_709, rgb=DISPLAY_GAMMA24), PROJECTOR)
    table = example_table()
    lut = LutPin(table.kind, table.digest, source("synthetic-look-table"), table.before, table.after)
    config = PipelinePin(System.OCIO, "2.4.2", source("synthetic-ocio-config"), "fixture-config-r1", "reference view and look")
    return Workflow(revision("shader-to-projector"), "Shader rendering to projector", (
        Stage("linear-resize", Operation.SCALE, shader, canvas, "Scale the linear render to destination raster centres."),
        Stage("render-reference", Operation.RENDER, canvas, preview, "Render scene light to nominal gamma 2.4 display code.", config),
        Stage("synthetic-look", Operation.LUT, preview, graded, "Apply the pinned demonstration curves in display code.", config, lut),
        Stage("projector-code", Operation.PACK, graded, link, "Quantize full-range output with clipping counted separately."),
    ))


def workflows() -> dict[str, object]:
    plans = (camera_workflow(), led_workflow(), projector_workflow())
    return {"schema_version": 1, "workflows": tuple(map(asdict, plans)), "reviews": tuple(asdict(audit_workflow(x)) for x in plans)}


ON = date(2026, 8, 1)


def display_fixture() -> tuple[Capability, Measurement]:
    display = DisplayIdentity("synthetic-proj-a", "Fixture Projector", "r1", "offline-reference-mode")
    encoding = replace(FORMAT_709, rgb=DISPLAY_GAMMA24)
    capability = Capability(display, (encoding,), 120., source("projector-capability"))
    measurement = Measurement(display, encoding, "synthetic meter", date(2026, 1, 1), ON, date(2027, 1, 1),
                              "Synthetic on-screen patch rehearsal, fixed viewing condition and encoding.",
                              (95.047, 100., 108.883), 100., .1, (
                                  Patch("dark", (4., 4., 4.), (4., 4., 4.)),
                                  Patch("mid", (20., 20., 20.), (20., 20.25, 20.)),
                                  Patch("bright", (72., 70., 69.), (72., 70., 69.)),
                              ), source("projector-synthetic-patches"))
    return capability, measurement


def display_report() -> dict[str, object]:
    cap, measurement = display_fixture()
    encoding = measurement.input_encoding
    unmeasured = assess_display(cap.display, on=ON, limit_delta_e76=2., input_encoding=encoding, capability=cap)
    synthetic = assess_display(cap.display, on=ON, limit_delta_e76=2., input_encoding=encoding, capability=cap,
                               measurement=measurement)
    return {
        "schema_version": 1, "capability": asdict(cap), "measurement": asdict(measurement),
        "capability_only": asdict(unmeasured), "synthetic_patch_review": asdict(synthetic),
    }


@dataclass(frozen=True)
class Case:
    id: str
    expected: object
    observed: object
    tolerance: float = 0.

    @property
    def passed(self) -> bool:
        if self.tolerance > 0 and isinstance(self.expected, (int, float)) and isinstance(self.observed, (int, float)):
            return abs(self.expected - self.observed) <= self.tolerance
        return self.expected == self.observed


def numeric_report() -> dict[str, object]:
    camera = convert_rgb(tuple3(encode_transfer(.18, Transfer.BT709_OETF)),
                         RGBEncoding(Space.BT709, Transfer.BT709_OETF, Referent.SCENE, Scale.RELATIVE), SCENE_AP1,
                         adaptation=Adaptation.BRADFORD, gamut=GamutPolicy.PRESERVE, ceiling=1)
    limited = replace(FORMAT_709, digital_range=DigitalRange.LIMITED)
    black = unpack_codes((16, 16, 16), limited, policy=Excursions.REJECT)
    headroom = unpack_codes((0, 16, 255), limited, policy=Excursions.PRESERVE)
    clipped = pack_codes((-.1, .5, 1.1), limited, policy=Excursions.CLIP)
    depth_8 = pack_codes((.5, .5, .5), FORMAT_709, policy=Excursions.REJECT)
    depth_10 = pack_codes((.5, .5, .5), replace(FORMAT_709, bit_depth=10), policy=Excursions.REJECT)
    yuv = unpack_codes((502, 512, 512), FORMAT_PQ, policy=Excursions.REJECT)
    y, cb, cr = yuv.values
    led_rgb = ycbcr_to_rgb((float(y), float(cb), float(cr)), Components.BT2020)
    tone = convert_rgb(tuple3(encode_transfer(1000., Transfer.PQ)), DISPLAY_PQ, DISPLAY_SRGB,
                       adaptation=Adaptation.NONE, gamut=GamutPolicy.CLIP, ceiling=1,
                       rendering=RenderIntent(Rendering.REINHARD, 100.))
    gamut = gamut_map((1.2, .4, -.1), Space.BT709, GamutPolicy.CLIP, ceiling=1)
    pattern = Plane(Extent(2, 1), (0., 1.))
    linear_scaled = scale_rgb((pattern, pattern, pattern), DISPLAY_SRGB, Extent(1, 1),
                              filter=Resample.BOX, domain=FilterDomain.LINEAR)[0]
    code_scaled = scale_rgb((pattern, pattern, pattern), DISPLAY_SRGB, Extent(1, 1),
                            filter=Resample.BOX, domain=FilterDomain.CODE)[0]
    tile = Plane(Extent(2, 2), (-.5, .5, .5, -.5))
    chroma = subsample_chroma(Plane(Extent(2, 2), (.5,) * 4), tile, tile, sampling=Sampling.YUV_420, siting=Siting.CENTER)
    cadence = plan_cadence(4, 24, 48, rounding=DurationRounding.EXACT)
    table = example_table()
    lut_values = table.apply((.5, .5, .5), expected_digest=table.digest, clamp_domain=False)
    before = SignalTags.from_encoding(FORMAT_PQ, MASTERING)
    after = replace(before, digital_range=None, hdr=replace(MASTERING, max_cll_cd_m2=None))
    loss = audit_metadata(before, after)
    peak = decode_transfer(led_rgb[0], Transfer.PQ)
    cases = (
        Case("srgb-mid-code", .2140411405, decode_transfer(.5, Transfer.SRGB), 1e-10),
        Case("pq-100-nit-code", .5080784215, encode_transfer(100., Transfer.PQ), 1e-10),
        Case("hlg-scene-knee", 1 / 12, decode_transfer(.5, Transfer.HLG_OETF), 1e-12),
        Case("bradford-camera-neutral", .18, camera.encoded[1], 1e-10),
        Case("legal-rgb-black", (0, 0, 0), black.values),
        Case("retained-headroom", (0, 2), headroom.nominal_excursions),
        Case("limited-code-clamp", (16, 126, 235), clipped.codes),
        Case("8-bit-midpoint-error", Fraction(1, 510), depth_8.quantization_error[0]),
        Case("10-bit-midpoint-error", Fraction(1, 2046), depth_10.quantization_error[0]),
        Case("pq-led-neutral-cd-m2", 92.24570899, peak, 1e-7),
        Case("explicit-hdr-sdr-tone-map", .958924, tone.encoded[0], .00001),
        Case("clip-destination-cube", (1., .4, 0.), gamut.values),
        Case("linear-light-average", .7353569831, linear_scaled.values[0], 1e-10),
        Case("nonlinear-code-average", .5, code_scaled.values[0], 1e-12),
        Case("centered-420-neutral-chroma", (0.,), chroma.cb.values),
        Case("cadence-repeat", (0, 0, 1, 1, 2, 2, 3, 3), cadence.source_indices),
        Case("lut-midpoint", (.5, .47, .45), lut_values),
        Case("subfield-metadata-loss", ("digital_range", "hdr.max_cll_cd_m2"), loss.lost),
    )
    return {"numeric_reference": tuple({**asdict(case), "passed": case.passed} for case in cases),
            "passed": sum(case.passed for case in cases), "total": len(cases)}


def tuple3(value: float) -> tuple[float, float, float]:
    return value, value, value


KNOWLEDGE = (
    {
        "system": "ACES",
        "release": "1.3",
        "source": "https://github.com/aces-aswf/aces-core/tree/v1.3",
        "practice": "Record an exact input transform and viewing transform. AP0 interchange and AP1 working primaries are distinct.",
    },
    {
        "system": "ACES",
        "release": "2.0.0+2025.04.04",
        "source": "https://github.com/aces-aswf/aces/tree/v2.0.0%2B2025.04.04",
        "practice": "Pin the exact release and output target. Recheck highlight and gamut rendering after a 1.x to 2.x migration.",
    },
    {
        "system": "OpenColorIO",
        "release": "2.4.2",
        "source": "https://github.com/AcademySoftwareFoundation/OpenColorIO/tree/v2.4.2",
        "practice": "Capture library version, config SHA-256, config profile, context, working space, look, display and view.",
    },
    {
        "system": "LUT workflow",
        "release": "local color contract 1",
        "source": "https://opencolorio.org/",
        "practice": "Bind original LUT bytes and canonical numerical table separately. Record input and output domain, interpolation, shaper order and slot.",
    },
    {
        "system": "Display patch verification",
        "release": "local color contract 1",
        "source": "https://www.itu.int/rec/R-REC-BT.2124",
        "practice": "Record mode, conditions, reference, instrument and patch details. Keep CIE76 results separate from other metrics such as delta E ITP.",
    },
)


def _encode(value: object) -> object:
    if isinstance(value, Fraction):
        return {"numerator": value.numerator, "denominator": value.denominator}
    if type(value) is date:
        return value.isoformat()
    raise TypeError("unsupported_color_report_value")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", nargs="?", choices=("numeric", "workflows", "display", "knowledge"), default="numeric")
    command = parser.parse_args(argv).artifact
    if command == "workflows":
        value: object = workflows()
    elif command == "display":
        value = display_report()
    elif command == "knowledge":
        value = KNOWLEDGE
    else:
        report = numeric_report()
        value = report
        print(json.dumps(value, indent=2, sort_keys=True, default=_encode, ensure_ascii=False, allow_nan=False))
        return 0 if report["passed"] == report["total"] else 1
    print(json.dumps(value, indent=2, sort_keys=True, default=_encode, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
