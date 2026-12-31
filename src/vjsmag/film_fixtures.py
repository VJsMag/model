"""Synthetic filmmaking briefs and 20 capture-to-delivery scenarios."""

import argparse
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
import json

from .film_budget import (
    Bitrate, PlaybackObservation, RateBasis, RateScope, TimedStream, active_picture_rate, packed_pcm_rate,
    playback_estimate, storage_plan,
)
from .film_craft import (
    PRACTICES, ArtNote, AxisSide, Exposure, Lens, Movement, PostStep, ProductionBrief, ScreenDirection,
    ShotPlan, ShotScale, Stage, exposure_change, lens_framing, shutter_seconds,
)
from .film_formats import (
    Alpha, AudioFormat, AudioPolicy, Cadence, CaptureFormat, CodecProfile, CodingStructure, Colour, Container, Delivery, Handoff,
    HandoffRole, ImageSequence, ImageType, Raster, SequenceEntry, VideoFormat, check_handoff,
)
from .film_timing import (
    Conform, FrameSpan, SyncEstimate, SyncMarker, TimecodeRate, TimecodeStart, conform_frames, seconds_for_frames,
    sync_estimate,
)
from .lineage import RevisionKey
from .signal_budget import Sampling
from .signal_types import Scan


def rev(identifier: str) -> RevisionKey:
    return RevisionKey("synthetic-film", identifier, "r1")


RATE_23976 = Fraction(24_000, 1001)
RATE_2997 = Fraction(30_000, 1001)
RATE_5994 = Fraction(60_000, 1001)
LENS = Lens(Fraction(50), Fraction(36), Fraction(24), Fraction(1))
EXPOSURE = Exposure(Fraction(24), Fraction(180), Fraction(4), Fraction(0), 400)
HD = Raster(1920, 1080, Fraction(1))
UHD = Raster(3840, 2160, Fraction(1))
COLOUR = Colour("fixture-primaries", "fixture-transfer", "fixture-matrix", "limited")
CODEC = CodecProfile("fixture-intermediate", "422-ten-bit", "revision-a", CodingStructure.INTRA_FRAME)
VIDEO = VideoFormat(HD, Cadence.CONSTANT, Fraction(24), Scan.PROGRESSIVE, None, CODEC, Sampling.YUV_422, 10,
                    COLOUR, Alpha.NONE)
PCM = AudioFormat(48_000, ("L", "R"), CodecProfile("pcm", "signed-packed", structure=CodingStructure.UNCOMPRESSED), 24)
FINISHING = Delivery(rev("finishing-master"), Container.MOV, VIDEO, AudioPolicy.REQUIRED, PCM)
SHOW = Delivery(rev("show-delivery"), Container.MOV, VIDEO, AudioPolicy.REQUIRED, PCM, drop_frame=False,
                expected_program_frames=720)
MASTER = Handoff(rev("show-file"), HandoffRole.PLAYBACK, CaptureFormat(Container.MOV, VIDEO, PCM), 720,
                 TimecodeStart(TimecodeRate(Fraction(24), False), "01:00:00:00", "synthetic-show-clock"))
PLATES = Delivery(rev("plate-delivery"), Container.IMAGE_SEQUENCE,
                  replace(VIDEO, codec=CodecProfile("fixture-image", "rgba", structure=CodingStructure.INTRA_FRAME),
                          sampling=Sampling.RGB,
                          colour=Colour("fixture-primaries", "linear", "rgb", "full"), alpha=Alpha.STRAIGHT),
                  AudioPolicy.ABSENT, require_sequence_inventory=True, image_type=ImageType.EXR)
TARGETS = (FINISHING, PLATES, SHOW)


def production_briefs() -> tuple[ProductionBrief, ...]:
    wide = ShotPlan("wide-room", ShotScale.WIDE, Movement.LOCKED,
                    "Place the doorway in the right third and leave foreground space.",
                    replace(LENS, focal_length_mm=Fraction(28)), EXPOSURE,
                    "Soft side key with enough fill to retain the doorway detail.",
                    ArtNote("Let viewers choose where to look before cutting closer.",
                            "A wider frame can make a small gesture less immediate."),
                    "entry", AxisSide.A, ScreenDirection.RIGHT)
    close = ShotPlan("close-gesture", ShotScale.CLOSE, Movement.DOLLY,
                     "Hold the wrist and object in the same focal plane during the approach.",
                     LENS, EXPOSURE, "Match the key direction across the cut.",
                     ArtNote("Make the hand movement legible and tactile.",
                             "A tighter frame removes the doorway as a spatial cue."),
                     "entry", AxisSide.A, ScreenDirection.RIGHT)
    keyed = ShotPlan("isolated-shape", ShotScale.MEDIUM, Movement.LOCKED,
                     "Reserve a margin around the silhouette for the matte.",
                     LENS, replace(EXPOSURE, fps=Fraction(48)), "Plan separation from the backing and keep its exposure consistent.",
                     ArtNote("Let the contour carry the rhythm of the scene.",
                             "A hard edge reads clearly at distance but can feel less integrated."))
    edit = PostStep(Stage.EDIT, HandoffRole.MASTER,
                    ArtNote("Cut on a repeated gesture, then widen to reveal the room.",
                            "Faster montage can trade spatial continuity for energy."),
                    ("Check screen direction and match-action points.", "Keep exact source and timeline timebases."))
    sound = PostStep(Stage.SOUND, HandoffRole.MASTER,
                     ArtNote("Let room tone bridge the cut.", "A hard audio cut can emphasize the change in space."),
                     ("Check paired sync anchors at the head and tail.", "Verify channel order on the supplied mix."))
    key = PostStep(Stage.KEY, HandoffRole.PLATE,
                   ArtNote("Keep translucent edges visible against the composite.",
                           "Aggressive spill correction can desaturate edge detail."),
                   ("Preserve a clean plate and editorial handles.", "Check the matte over light and dark test backgrounds."))
    comp = PostStep(Stage.VFX, HandoffRole.COMPOSITE,
                    ArtNote("Align foreground contrast with the drawn background.",
                            "Strong separation can support a deliberately graphic result."),
                    ("Confirm colour transform, alpha convention and numbered frame inventory.",))
    grade = PostStep(Stage.GRADE, HandoffRole.MASTER,
                     ArtNote("Preserve shadow detail for a slowly revealed space.", "More contrast may obscure small cues."),
                     ("Check transfer function, range and display target on known test material.",))
    graphics = PostStep(Stage.GRAPHICS, HandoffRole.MASTER,
                        ArtNote("Let titles follow the pacing of the projected shape.",
                                "Short holds may be harder to read at venue distance."),
                        ("Review type size, safe area and timing at target canvas dimensions.",))
    live = PostStep(Stage.LIVE, HandoffRole.PLAYBACK,
                    ArtNote("Enter the sequence on a cue with a quiet still fallback.",
                            "Long loops can soften the sense of a decisive edit."),
                    ("Confirm decode and media-read headroom on the exact player.",
                     "Rehearse loop, audio cue and fallback timing on a cleared test asset."))
    return (
        ProductionBrief(rev("brief-room-cut"), "Plan a short room sequence around action continuity.",
                        (wide, close), (edit, sound, grade), FINISHING.reference),
        ProductionBrief(rev("brief-shape-plate"), "Plan a synthetic keyed plate and its VFX handoff.",
                        (keyed,), (key, comp, grade), PLATES.reference),
        ProductionBrief(rev("brief-cinema-to-show"), "Adapt a timed cinema sequence to an operator-cued live canvas.",
                        (wide, close, keyed), (edit, graphics, sound, live), SHOW.reference),
    )


@dataclass(frozen=True)
class Scenario:
    id: str
    question: str
    expected: object
    computed: object

    @property
    def passed(self) -> bool:
        return self.expected == self.computed


def _handoff_with_video(video: VideoFormat, *, frames: int | None = 720) -> Handoff:
    return replace(MASTER, format=replace(MASTER.format, video=video), frames=frames, timecode=None)


def _missing_label(mode: TimecodeRate, label: str) -> str:
    try:
        mode.parse(label)
    except ValueError as exc:
        return str(exc)
    return "label_accepted"


def _sync(points: tuple[tuple[int | Fraction, int | Fraction], ...]) -> SyncEstimate:
    markers = tuple(SyncMarker(f"anchor-{i}", Fraction(picture), Fraction(audio))
                    for i, (picture, audio) in enumerate(points))
    return sync_estimate(markers, clock_reference="synthetic-anchor-clock", offset_tolerance_s=Fraction(1, 50),
                         drift_tolerance_s=Fraction(1, 100))


def scenarios() -> tuple[Scenario, ...]:
    angle = shutter_seconds(180, RATE_23976)
    lens = lens_framing(LENS, 5)
    exposure = exposure_change(EXPOSURE, replace(EXPOSURE, fps=Fraction(48), iso_setting=800))
    df30, df60 = TimecodeRate(RATE_2997, True), TimecodeRate(RATE_5994, True)
    ndf = TimecodeRate(RATE_23976, False)
    fractional = replace(_handoff_with_video(replace(VIDEO, fps=RATE_23976)),
                         timecode=TimecodeStart(ndf, "01:00:00:00", "synthetic-fractional-clock"))
    mismatch = check_handoff(fractional, SHOW)
    vfr = check_handoff(_handoff_with_video(replace(VIDEO, cadence=Cadence.VARIABLE), frames=None), SHOW)
    retime = conform_frames(600, 25, 24, Conform.REINTERPRET)
    raw = active_picture_rate(replace(VIDEO, raster=UHD))
    pcm = packed_pcm_rate(PCM)
    audio = Bitrate(pcm.value, pcm.value, RateBasis.DECLARED, RateScope.AUDIO, "packed PCM calculation")
    assumed = Bitrate(Fraction(100_000_000), None, RateBasis.ASSUMED, RateScope.VIDEO, "synthetic video average")
    storage = storage_plan((TimedStream("picture", assumed, Fraction(120)), TimedStream("sound", audio, Fraction(120))),
                           mux_overhead_fraction=Fraction(1, 100), fixed_bytes_per_copy=400, copies=2)
    peak_only = replace(assumed, average_bit_s=None, peak_bit_s=Fraction(140_000_000))
    unknown = storage_plan((TimedStream("picture", peak_only, Fraction(60)), TimedStream("sound", audio, Fraction(60))),
                           mux_overhead_fraction=Fraction(0), fixed_bytes_per_copy=0, copies=1)
    sequence = ImageSequence("plate", ImageType.EXR, 4, FrameSpan(1001, 1006),
                             tuple(SequenceEntry(i, 1000) for i in (1001, 1002, 1004, 1004, 1005)))
    inventory = sequence.reconcile()
    comp = Handoff(rev("fixture-composite"), HandoffRole.COMPOSITE,
                   CaptureFormat(Container.IMAGE_SEQUENCE, replace(PLATES.video, alpha=Alpha.PREMULTIPLIED), None),
                   5, sequence=replace(sequence, inventory=tuple(SequenceEntry(i, 1000) for i in range(1001, 1006))),
                   handles_before=1, handles_after=1)
    alpha = check_handoff(comp, PLATES)
    transfer = check_handoff(replace(MASTER, format=replace(MASTER.format,
                             video=replace(VIDEO, colour=replace(COLOUR, transfer="different-transfer")),
                             audio=replace(PCM, layout=("R", "L")))), SHOW)
    offset = _sync(((0, Fraction(2, 25)), (60, 60 + Fraction(2, 25))))
    drift = _sync(((0, 0), (600, 600 + Fraction(3, 50))))
    inconsistent = _sync(((0, 0), (100, 100 + Fraction(2, 25)), (200, 200)))
    demand = Bitrate(Fraction(100_000_000), Fraction(150_000_000), RateBasis.ASSUMED, RateScope.WHOLE_FILE,
                     "synthetic playback load", Fraction(1, 5))
    degraded = playback_estimate(PlaybackObservation(240, 12, Fraction(90_000_000), Fraction(160_000_000), Fraction(1),
                                                     Fraction(1, 20), "synthetic playback trial"), demand, 24)
    matched = check_handoff(MASTER, SHOW)
    return (
        Scenario("shutter-angle", "What exposure duration does 180° at 24000/1001 fps imply?", Fraction(1001, 48_000), angle),
        Scenario("lens-framing", "How wide is the nominal frame on a plane 5 m from a 50 mm lens with a 36 mm active width?",
                 Fraction(18, 5), lens.plane_width_m),
        Scenario("exposure-and-iso", "How do a move from 24 to 48 fps and a separate doubling of ISO setting differ?",
                 (-1., 1.), (exposure.light_at_sensor_stops, exposure.iso_setting_stops)),
        Scenario("drop-minute-boundary", "Which 29.97 DF label follows frame index 1799?",
                 ("00:01:00;02", 1800), (df30.format(1800), df30.parse("00:01:00;02"))),
        Scenario("drop-invalid-label", "Is ;03 valid at the start of non-tenth minute 1 at 59.94 DF?",
                 "skipped_drop_frame_label", _missing_label(df60, "00:01:00;03")),
        Scenario("ndf-elapsed", "How many elapsed seconds does the 23.976 NDF label 01:00:00:00 represent from zero?",
                 Fraction(18_018, 5), seconds_for_frames(ndf.parse("01:00:00:00"), ndf.fps)),
        Scenario("fractional-rate-delivery", "Does a 23.976 file match an exact 24 fps destination?",
                 (("video.fps", "mismatch"),), tuple((item.field, item.status) for item in mismatch.differences)),
        Scenario("vfr-constant-delivery", "Can nominal 24 fps and a missing frame count satisfy a CFR handoff?",
                 (("frames", "unknown"), ("program_frames", "unknown"), ("timecode.drop_frame", "unknown"),
                  ("video.cadence", "mismatch")),
                 tuple((item.field, item.status) for item in vfr.differences)),
        Scenario("reinterpret-25-to-24", "How long is a 600-frame 25 fps clip after reinterpretation at 24 fps?",
                 (600, Fraction(24), Fraction(25), "retime_or_edit_audio_explicitly"),
                 (retime.output_frames, retime.source_duration_s, retime.output_duration_s, retime.audio_duration_action)),
        Scenario("uncompressed-rate", "What is the active picture rate for 3840 × 2160 at 24 fps, 10-bit 4:2:2?",
                 (Fraction(3_981_312_000), "bit/s"), (raw.value, raw.unit)),
        Scenario("payload-plus-audio-storage", "Budget 120 seconds of video and stereo PCM with stated mux overhead and two copies.",
                 (1_549_906_000, 3_099_812_000), (storage.bytes_per_copy, storage.bytes_total)),
        Scenario("peak-is-not-an-average", "What is known when only the peak video rate and average PCM rate are supplied?",
                 (None, 17_280_000, ("picture",)), (unknown.bytes_total, unknown.known_subtotal_bytes_per_copy,
                                                   unknown.missing_average)),
        Scenario("missing-and-duplicate-plates", "Can the supplied numbered image inventory satisfy the requested range?",
                 ("inventory_mismatch", (FrameSpan(1003, 1004),), (1004,), None),
                 (inventory.status, inventory.gaps, inventory.duplicate_numbers, inventory.bytes_total)),
        Scenario("matte-alpha-mode", "Does a premultiplied plate match a straight-alpha contract with valid handles?",
                 (3, ("video.alpha",)), (comp.program_frames, tuple(item.field for item in alpha.differences))),
        Scenario("transfer-and-channel-order", "Which declared dimensions differ when transfer and L/R order change?",
                 ("audio.layout", "video.colour.transfer"), tuple(item.field for item in transfer.differences)),
        Scenario("constant-sync-offset", "What do two anchors 60 s apart with the same +80 ms audio offset show?",
                 ("offset", Fraction(2, 25), Fraction(0)), (offset.status, offset.first_audio_minus_picture_s, offset.slope_ppm)),
        Scenario("drifting-sync", "What slope follows when aligned audio grows 60 ms late across 600 s?",
                 ("drift", Fraction(100)), (drift.status, drift.slope_ppm)),
        Scenario("nonlinear-sync-anchors", "What if the middle sync mark is 80 ms late and both endpoints align?",
                 ("inconsistent_with_linear_drift", Fraction(2, 25)), (inconsistent.status, inconsistent.max_anchor_residual_s)),
        Scenario("degraded-live-playback", "What do dropped frames, inadequate sustained read and over-budget decoding support?",
                 ("degraded_observation", Fraction(1, 20), -10_000_000, None, Fraction(-1, 120)),
                 (degraded.status, degraded.dropped_fraction, degraded.read_margin_bit_s, degraded.burst_margin_bit_s,
                  degraded.decode_margin_s)),
        Scenario("matching-live-metadata", "What conclusion follows from an exact synthetic live handoff with only metadata?",
                 ("matches_declared_metadata", ()), (matched.status, matched.differences)),
    )


def evaluation() -> dict[str, object]:
    records = scenarios()
    return {"basis": "synthetic_analytic_fixtures", "passed": sum(case.passed for case in records), "total": len(records),
            "scenarios": tuple({**asdict(case), "passed": case.passed} for case in records)}


def _encode(value: object) -> object:
    if type(value) is Fraction:
        return {"numerator": value.numerator, "denominator": value.denominator}
    raise TypeError("unsupported_film_report_value")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", nargs="?", choices=("evaluate", "briefs", "craft", "cases"), default="evaluate")
    options = parser.parse_args(argv)
    artifact: object
    status = 0
    if options.artifact == "briefs":
        artifact = {"briefs": tuple(map(asdict, production_briefs())), "delivery_targets": tuple(map(asdict, TARGETS))}
    elif options.artifact == "craft":
        artifact = list(map(asdict, PRACTICES))
    elif options.artifact == "cases":
        artifact = [{"id": item.id, "question": item.question} for item in scenarios()]
    else:
        report = evaluation()
        artifact = report
        status = 0 if report["passed"] == report["total"] else 1
    print(json.dumps(artifact, sort_keys=True, indent=2, default=_encode, ensure_ascii=False, allow_nan=False))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
