"""Metadata-only production formats, sequence inventories and destination contracts."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
import re

from .film_timing import FrameSpan, TimecodeRate, TimecodeStart, frame_index, frame_rate
from .lineage import RevisionKey, text
from .signal_budget import Sampling, count, positive
from .signal_types import Scan


def _identifier(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", value) is None:
        raise ValueError("portable_media_identifier_required")


class Container(StrEnum):
    MOV = "mov"
    MP4 = "mp4"
    MXF = "mxf"
    MKV = "mkv"
    IMAGE_SEQUENCE = "image_sequence"


class Cadence(StrEnum):
    CONSTANT = "constant_frame_rate"
    VARIABLE = "variable_frame_rate"
    UNKNOWN = "unknown"


class FieldOrder(StrEnum):
    TOP_FIRST = "top_field_first"
    BOTTOM_FIRST = "bottom_field_first"


class Alpha(StrEnum):
    NONE = "none"
    STRAIGHT = "straight"
    PREMULTIPLIED = "premultiplied"


class CodingStructure(StrEnum):
    UNCOMPRESSED = "uncompressed"
    INTRA_FRAME = "intra_frame"
    INTER_FRAME = "inter_frame"


@dataclass(frozen=True)
class Raster:
    width_px: int
    height_px: int
    pixel_aspect: Fraction

    def __post_init__(self) -> None:
        if max(count(self.width_px), count(self.height_px)) > 65536:
            raise ValueError("production_raster_exceeds_limit")
        aspect = positive(self.pixel_aspect)
        if not Fraction(1, 16) <= aspect <= 16:
            raise ValueError("invalid_pixel_aspect")
        object.__setattr__(self, "pixel_aspect", aspect)

    @property
    def display_aspect(self) -> Fraction:
        return Fraction(self.width_px, self.height_px) * self.pixel_aspect


@dataclass(frozen=True)
class CodecProfile:
    codec: str
    profile: str | None
    level: str | None = None
    structure: CodingStructure | None = None

    def __post_init__(self) -> None:
        text(self.codec, limit=128)
        for value in (self.profile, self.level):
            if value is not None:
                text(value, limit=128)
        if self.structure is not None and type(self.structure) is not CodingStructure:
            raise ValueError("invalid_coding_structure")


@dataclass(frozen=True)
class Colour:
    primaries: str | None
    transfer: str | None
    matrix: str | None
    range: str | None

    def __post_init__(self) -> None:
        for value in (self.primaries, self.transfer, self.matrix, self.range):
            if value is not None:
                text(value, limit=128)


@dataclass(frozen=True)
class VideoFormat:
    raster: Raster | None
    cadence: Cadence
    fps: Fraction | None
    scan: Scan | None
    field_order: FieldOrder | None
    codec: CodecProfile | None
    sampling: Sampling | None
    bits_per_component: int | None
    colour: Colour | None
    alpha: Alpha | None

    def __post_init__(self) -> None:
        if type(self.cadence) is not Cadence:
            raise ValueError("explicit_cadence_required")
        if self.fps is not None:
            object.__setattr__(self, "fps", frame_rate(self.fps))
        if self.cadence is Cadence.CONSTANT and self.fps is None:
            raise ValueError("constant_cadence_requires_exact_fps")
        if self.cadence is Cadence.UNKNOWN and self.fps is not None:
            raise ValueError("unknown_cadence_cannot_assert_rate")
        for value, cls in ((self.scan, Scan), (self.field_order, FieldOrder),
                           (self.sampling, Sampling), (self.alpha, Alpha)):
            if value is not None and type(value) is not cls:
                raise ValueError("invalid_video_field")
        if self.field_order is not None and self.scan is not Scan.INTERLACED:
            raise ValueError("field_order_requires_interlaced_scan")
        if self.bits_per_component is not None and not 1 <= count(self.bits_per_component) <= 64:
            raise ValueError("invalid_component_depth")
        if self.raster is not None:
            if self.sampling in (Sampling.YUV_420, Sampling.YUV_422) and self.raster.width_px % 2:
                raise ValueError("subsampled_width_must_be_even")
            if self.sampling is Sampling.YUV_420 and self.raster.height_px % 2:
                raise ValueError("subsampled_height_must_be_even")


@dataclass(frozen=True)
class AudioFormat:
    sample_rate_hz: int | None
    layout: tuple[str, ...] | None
    codec: CodecProfile | None
    bits_per_sample: int | None

    def __post_init__(self) -> None:
        if self.sample_rate_hz is not None and count(self.sample_rate_hz) > 768_000:
            raise ValueError("invalid_audio_sample_rate")
        if self.layout is not None:
            if type(self.layout) is not tuple or not 1 <= len(self.layout) <= 64 or len(set(self.layout)) != len(self.layout):
                raise ValueError("invalid_audio_channel_layout")
            for channel in self.layout:
                text(channel, limit=32)
        if self.bits_per_sample is not None and count(self.bits_per_sample) > 64:
            raise ValueError("invalid_audio_sample_depth")


@dataclass(frozen=True)
class SequenceEntry:
    frame: int
    bytes: int | None

    def __post_init__(self) -> None:
        frame_index(self.frame)
        if self.bytes is not None and (type(self.bytes) is not int or self.bytes < 0):
            raise ValueError("nonnegative_image_bytes_required")


class ImageType(StrEnum):
    EXR = "exr"
    DPX = "dpx"
    TIFF = "tiff"
    PNG = "png"


@dataclass(frozen=True)
class SequenceInventory:
    frame_count: int
    reported_unique_frames: int
    gaps: tuple[FrameSpan, ...]
    duplicate_numbers: tuple[int, ...]
    outside_range: tuple[int, ...]
    bytes_total: int | None
    status: str


@dataclass(frozen=True)
class ImageSequence:
    """Inventory of frame numbers and optional sizes. File data is never opened."""

    stem: str
    image: ImageType
    padding: int
    frames: FrameSpan
    inventory: tuple[SequenceEntry, ...] | None

    def __post_init__(self) -> None:
        _identifier(self.stem)
        if type(self.image) is not ImageType or type(self.padding) is not int or not 1 <= self.padding <= 12:
            raise ValueError("invalid_image_sequence_naming")
        if self.frames.end_exclusive > 10**self.padding:
            raise ValueError("sequence_exceeds_declared_padding")
        if self.inventory is not None and (type(self.inventory) is not tuple or len(self.inventory) > 100_000):
            raise ValueError("sequence_inventory_exceeds_limit")

    def filename(self, frame: int) -> str:
        if not self.frames.first <= frame_index(frame) < self.frames.end_exclusive:
            raise ValueError("image_frame_outside_declared_range")
        return f"{self.stem}.{frame:0{self.padding}d}.{self.image.value}"

    def reconcile(self) -> SequenceInventory:
        if self.inventory is None:
            return SequenceInventory(self.frames.count, 0, (), (), (), None, "inventory_unobserved")
        unique: dict[int, int | None] = {}
        duplicate = set()
        outside = set()
        for item in self.inventory:
            if self.frames.first <= item.frame < self.frames.end_exclusive:
                if item.frame in unique:
                    duplicate.add(item.frame)
                else:
                    unique[item.frame] = item.bytes
            else:
                outside.add(item.frame)
        gaps = []
        next_expected = self.frames.first
        for number in sorted(unique):
            if next_expected < number:
                gaps.append(FrameSpan(next_expected, number))
            next_expected = number + 1
        if next_expected < self.frames.end_exclusive:
            gaps.append(FrameSpan(next_expected, self.frames.end_exclusive))
        complete = not (duplicate or outside or gaps)
        total = sum(size for size in unique.values() if size is not None) if complete and None not in unique.values() else None
        return SequenceInventory(self.frames.count, len(unique), tuple(gaps), tuple(sorted(duplicate)),
                                 tuple(sorted(outside)), total, "inventory_matches" if complete else "inventory_mismatch")


@dataclass(frozen=True)
class CaptureFormat:
    container: Container | None
    video: VideoFormat
    audio: AudioFormat | None
    audio_presence_known: bool = True

    def __post_init__(self) -> None:
        if self.container is not None and type(self.container) is not Container:
            raise ValueError("invalid_capture_container")
        if type(self.audio_presence_known) is not bool or not self.audio_presence_known and self.audio is not None:
            raise ValueError("audio_presence_conflicts_with_declared_track")


class HandoffRole(StrEnum):
    ORIGINAL = "camera_original"
    PROXY = "editorial_proxy"
    PLATE = "vfx_plate"
    COMPOSITE = "vfx_return"
    MASTER = "finishing_master"
    PLAYBACK = "live_playback"


@dataclass(frozen=True)
class Handoff:
    revision: RevisionKey
    role: HandoffRole
    format: CaptureFormat
    frames: int | None = None
    timecode: TimecodeStart | None = None
    sequence: ImageSequence | None = None
    handles_before: int = 0
    handles_after: int = 0

    def __post_init__(self) -> None:
        if type(self.revision) is not RevisionKey or type(self.role) is not HandoffRole:
            raise ValueError("exact_handoff_revision_and_role_required")
        frame_index(self.handles_before)
        frame_index(self.handles_after)
        video = self.format.video
        if self.timecode is not None and (video.cadence is not Cadence.CONSTANT or self.timecode.rate.fps != video.fps):
            raise ValueError("handoff_timecode_requires_matching_constant_rate")
        if self.sequence is not None and (self.format.container is not Container.IMAGE_SEQUENCE
                or self.frames is not None and self.frames != self.sequence.frames.count):
            raise ValueError("image_sequence_does_not_match_handoff")
        frames = self.declared_frames
        if frames is not None and frame_index(frames) <= self.handles_before + self.handles_after:
            raise ValueError("handles_require_nonempty_program_range")

    @property
    def declared_frames(self) -> int | None:
        if self.frames is not None:
            return self.frames
        return self.sequence.frames.count if self.sequence is not None else None

    @property
    def program_frames(self) -> int | None:
        frames = self.declared_frames
        return None if frames is None else frames - self.handles_before - self.handles_after


class AudioPolicy(StrEnum):
    OPTIONAL = "optional"
    REQUIRED = "required"
    ABSENT = "absent"


@dataclass(frozen=True)
class Delivery:
    reference: RevisionKey
    container: Container
    video: VideoFormat
    audio_policy: AudioPolicy
    audio: AudioFormat | None = None
    drop_frame: bool | None = None
    require_sequence_inventory: bool = False
    require_declared_frame_count: bool = True
    expected_program_frames: int | None = None
    image_type: ImageType | None = None

    def __post_init__(self) -> None:
        if (type(self.reference) is not RevisionKey or type(self.container) is not Container
                or type(self.audio_policy) is not AudioPolicy):
            raise ValueError("invalid_delivery_contract")
        if self.audio_policy is AudioPolicy.ABSENT and self.audio is not None:
            raise ValueError("absent_audio_cannot_have_required_format")
        if self.drop_frame is not None and (type(self.drop_frame) is not bool or self.video.cadence is not Cadence.CONSTANT):
            raise ValueError("delivery_timecode_requires_constant_rate")
        if self.drop_frame is not None and self.video.fps is not None:
            TimecodeRate(self.video.fps, self.drop_frame)
        if type(self.require_sequence_inventory) is not bool or type(self.require_declared_frame_count) is not bool:
            raise ValueError("invalid_delivery_contract")
        if self.image_type is not None and type(self.image_type) is not ImageType:
            raise ValueError("invalid_delivery_image_type")
        if (self.require_sequence_inventory or self.image_type is not None) and self.container is not Container.IMAGE_SEQUENCE:
            raise ValueError("inventory_requirement_requires_image_sequence")
        if self.expected_program_frames is not None and frame_index(self.expected_program_frames) == 0:
            raise ValueError("delivery_requires_nonempty_program")


@dataclass(frozen=True, order=True)
class Difference:
    field: str
    status: str


@dataclass(frozen=True)
class Conformance:
    target: RevisionKey
    status: str
    differences: tuple[Difference, ...]


def _compare(differences: list[Difference], field: str, expected: object, actual: object) -> None:
    if expected is not None and expected != actual:
        differences.append(Difference(field, "unknown" if actual is None else "mismatch"))


def _codec(differences: list[Difference], field: str, expected: CodecProfile | None, actual: CodecProfile | None) -> None:
    if expected is not None:
        for key in ("codec", "profile", "level", "structure"):
            _compare(differences, f"{field}.{key}", getattr(expected, key), getattr(actual, key, None))


def check_handoff(handoff: Handoff, delivery: Delivery) -> Conformance:
    """Compare metadata against a supplied delivery contract. No decoding or certification takes place."""
    problems: list[Difference] = []
    actual = handoff.format
    _compare(problems, "container", delivery.container, actual.container)
    expected_video, video = delivery.video, actual.video
    for key in ("raster", "scan", "field_order", "sampling", "bits_per_component", "alpha"):
        _compare(problems, f"video.{key}", getattr(expected_video, key), getattr(video, key))
    cadence = None if video.cadence is Cadence.UNKNOWN else video.cadence
    if expected_video.cadence is not Cadence.UNKNOWN:
        _compare(problems, "video.cadence", expected_video.cadence, cadence)
    if expected_video.cadence is Cadence.CONSTANT and video.cadence is Cadence.CONSTANT:
        _compare(problems, "video.fps", expected_video.fps, video.fps)
    if expected_video.colour is not None:
        for key in ("primaries", "transfer", "matrix", "range"):
            _compare(problems, f"video.colour.{key}", getattr(expected_video.colour, key), getattr(video.colour, key, None))
    _codec(problems, "video", expected_video.codec, video.codec)
    if delivery.audio_policy is not AudioPolicy.OPTIONAL:
        presence = actual.audio is not None if actual.audio_presence_known else None
        _compare(problems, "audio.present", delivery.audio_policy is AudioPolicy.REQUIRED, presence)
    if delivery.audio is not None and (actual.audio is not None or not actual.audio_presence_known):
        for key in ("sample_rate_hz", "layout", "bits_per_sample"):
            _compare(problems, f"audio.{key}", getattr(delivery.audio, key), getattr(actual.audio, key, None))
        _codec(problems, "audio", delivery.audio.codec, getattr(actual.audio, "codec", None))
    if delivery.drop_frame is not None:
        mode = handoff.timecode.rate.drop_frame if handoff.timecode is not None else None
        _compare(problems, "timecode.drop_frame", delivery.drop_frame, mode)
    if delivery.require_declared_frame_count and handoff.declared_frames is None:
        problems.append(Difference("frames", "unknown"))
    _compare(problems, "program_frames", delivery.expected_program_frames, handoff.program_frames)
    if delivery.image_type is not None:
        _compare(problems, "image_sequence.type", delivery.image_type, handoff.sequence.image if handoff.sequence else None)
    if delivery.require_sequence_inventory:
        inventory = handoff.sequence.reconcile() if handoff.sequence is not None else None
        if inventory is None or inventory.status == "inventory_unobserved":
            problems.append(Difference("image_sequence.inventory", "unknown"))
        elif inventory.status != "inventory_matches":
            problems.append(Difference("image_sequence.inventory", "mismatch"))
    status = "metadata_mismatch" if any(item.status == "mismatch" for item in problems) else (
        "insufficient_metadata" if problems else "matches_declared_metadata")
    return Conformance(delivery.reference, status, tuple(sorted(problems)))
