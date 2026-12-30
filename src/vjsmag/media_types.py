"""Local media contracts. Times use exact seconds and retain source coordinates."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from fractions import Fraction
from hashlib import sha256
import json
import re
from typing import Protocol
from urllib.parse import urlsplit

from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, RevisionKey, text

MAX_ASSET_BYTES = 64 * 1024**2
MAX_SECONDS = 120
MAX_FRAMES = 24
MAX_FRAME_EDGE = 192


def digest(value: str) -> None:
    if type(value) is not str or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("invalid_media_digest")


def integer(value: int, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError("invalid_media_integer")


def exact(value: Fraction) -> None:
    if type(value) is not Fraction or value.denominator > 10**12 or abs(value) > 10**12:
        raise ValueError("invalid_exact_media_time")


def canonical(record: object) -> str:
    def encode(value: object) -> str:
        if type(value) is Fraction:
            return str(value)
        raise TypeError("invalid_media_serialization")

    return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=encode, allow_nan=False)


class Collection(StrEnum):
    MAG_EDITORIAL = "vjs_mag_editorial"
    VJS_TV = "vjs_tv_performance"
    THIRD_PARTY = "third_party"
    PRIVATE_REHEARSAL = "private_rehearsal"
    LICENSED = "licensed_recording"


class Hosting(StrEnum):
    LOCAL = "authorized_local"
    EXTERNAL = "external_link"


@dataclass(frozen=True)
class Asset:
    source: RevisionKey
    component: RevisionKey
    snapshot_sha256: str
    collection: Collection
    hosting: Hosting
    intended_use: str
    external_url: str | None = None

    def __post_init__(self) -> None:
        if type(self.source) is not RevisionKey or type(self.component) is not RevisionKey:
            raise ValueError("typed_media_revision_required")
        digest(self.snapshot_sha256)
        if type(self.collection) is not Collection or type(self.hosting) is not Hosting:
            raise ValueError("invalid_media_classification")
        text(self.intended_use, limit=128)
        if self.hosting is Hosting.EXTERNAL:
            if self.external_url is None:
                raise ValueError("external_reference_required")
            text(self.external_url)
            url = urlsplit(self.external_url)
            if (url.scheme not in {"https", "http"} or not url.hostname or url.username is not None
                    or url.password is not None or any(c.isspace() or c == "\\" for c in self.external_url)):
                raise ValueError("invalid_external_reference")
        elif self.external_url is not None:
            raise ValueError("local_asset_requires_local_attachment")

    @property
    def id(self) -> str:
        return stable_id("media-asset-v1", canonical(asdict(self)))


@dataclass(frozen=True, order=True)
class Span:
    start: Fraction
    end: Fraction

    def __post_init__(self) -> None:
        exact(self.start)
        exact(self.end)
        if not 0 <= self.start < self.end <= MAX_SECONDS:
            raise ValueError("invalid_media_interval")

    def contains(self, point: Fraction) -> bool:
        return self.start <= point < self.end


class TrackKind(StrEnum):
    AUDIO = "audio"
    VIDEO = "video"


@dataclass(frozen=True)
class Track:
    index: int
    kind: TrackKind
    codec: str
    time_base: Fraction
    start_pts: int | None
    duration_ts: int | None
    width: int | None = None
    height: int | None = None
    sample_rate: int | None = None

    def __post_init__(self) -> None:
        integer(self.index, 0, 63)
        text(self.codec, limit=80)
        exact(self.time_base)
        if type(self.kind) is not TrackKind or self.time_base <= 0:
            raise ValueError("invalid_media_track")
        if self.start_pts is not None:
            integer(self.start_pts, -(2**62), 2**62)
        if self.duration_ts is not None:
            integer(self.duration_ts, 1, 2**62)
        if self.kind is TrackKind.VIDEO:
            if self.width is None or self.height is None or self.sample_rate is not None:
                raise ValueError("video_dimensions_required")
            integer(self.width, 1, 4096)
            integer(self.height, 1, 2160)
        elif self.sample_rate is None or self.height is not None or self.width is not None:
            raise ValueError("audio_rate_required")
        else:
            integer(self.sample_rate, 8_000, 96_000)


@dataclass(frozen=True)
class Metadata:
    container: str
    duration: Fraction
    origin: Fraction
    tracks: tuple[Track, ...]

    def __post_init__(self) -> None:
        text(self.container, limit=128)
        exact(self.duration)
        exact(self.origin)
        if (not 0 < self.duration <= MAX_SECONDS or not 1 <= len(self.tracks) <= 8
                or len({item.index for item in self.tracks}) != len(self.tracks)):
            raise ValueError("invalid_media_metadata")

    def first(self, kind: TrackKind) -> Track | None:
        return min((item for item in self.tracks if item.kind is kind), key=lambda item: item.index, default=None)


@dataclass(frozen=True)
class Point:
    stream: int
    ordinal: int
    pts: int
    time_base: Fraction
    at: Fraction

    def __post_init__(self) -> None:
        integer(self.stream, 0, 63)
        integer(self.ordinal, 0, 14_400)
        integer(self.pts, -(2**62), 2**62)
        exact(self.time_base)
        exact(self.at)
        if self.time_base <= 0 or not 0 <= self.at < MAX_SECONDS:
            raise ValueError("invalid_frame_coordinate")


@dataclass(frozen=True)
class Frame:
    point: Point
    width: int
    height: int
    rgb: bytes

    def __post_init__(self) -> None:
        integer(self.width, 1, MAX_FRAME_EDGE)
        integer(self.height, 1, MAX_FRAME_EDGE)
        if type(self.rgb) is not bytes or len(self.rgb) != self.width * self.height * 3:
            raise ValueError("invalid_sampled_pixels")

    @property
    def sha256(self) -> str:
        return sha256(self.rgb).hexdigest()


@dataclass(frozen=True)
class PCM:
    stream: int
    start: Fraction
    rate: int
    samples: bytes

    def __post_init__(self) -> None:
        integer(self.stream, 0, 63)
        exact(self.start)
        integer(self.rate, 8_000, 96_000)
        if (type(self.samples) is not bytes or not 2 <= len(self.samples) <= self.rate * MAX_SECONDS * 2
                or len(self.samples) % 2 or not 0 <= self.start < self.end <= MAX_SECONDS):
            raise ValueError("invalid_pcm_window")

    @property
    def count(self) -> int:
        return len(self.samples) // 2

    @property
    def end(self) -> Fraction:
        return self.start + Fraction(self.count, self.rate)

    def at(self, sample: int) -> Fraction:
        integer(sample, 0, self.count)
        return self.start + Fraction(sample, self.rate)


@dataclass(frozen=True)
class Speech:
    first_sample: int
    last_sample: int
    text: str
    speaker_cluster: int | None = None

    def __post_init__(self) -> None:
        integer(self.first_sample, 0, 96_000 * MAX_SECONDS)
        integer(self.last_sample, self.first_sample + 1, 96_000 * MAX_SECONDS)
        text(self.text, limit=512)
        if any(ord(char) < 32 or ord(char) == 127 for char in self.text):
            raise ValueError("invalid_caption_characters")
        if self.speaker_cluster is not None:
            integer(self.speaker_cluster, 1, 32)


class AudioLabel(StrEnum):
    SPEECH = "speech"
    SILENCE = "silence"
    NON_SPEECH = "non_speech_or_unresolved"


@dataclass(frozen=True)
class AudioCue:
    id: str
    span: Span
    stream: int | None
    label: AudioLabel
    original: str = ""
    speaker_cluster: int | None = None
    first_sample: int | None = None
    last_sample: int | None = None

    @property
    def speaker_status(self) -> str:
        return "unverified_cluster" if self.speaker_cluster is not None else "unknown"


class VisualKind(StrEnum):
    VISIBLE = "visible_candidate"
    OCR = "ocr_candidate"
    HYPOTHESIS = "hypothesis"


_VISIBLE = frozenset({"red", "blue", "green", "white", "black", "square", "circle", "grid", "slate", "text_region"})
_HYPOTHESES = frozenset({"possible_alignment_grid", "possible_cue_boundary", "possible_setup_slate"})


@dataclass(frozen=True)
class Visual:
    kind: VisualKind
    label: str
    region: tuple[int, int, int, int]

    def __post_init__(self) -> None:
        text(self.label, limit=160)
        if type(self.kind) is not VisualKind or len(self.region) != 4 or any(ord(char) < 32 for char in self.label):
            raise ValueError("invalid_visual_candidate")
        if (self.kind is VisualKind.VISIBLE and self.label not in _VISIBLE
                or self.kind is VisualKind.HYPOTHESIS and self.label not in _HYPOTHESES):
            raise ValueError("unsupported_visual_label")
        for value in self.region:
            integer(value, 0, MAX_FRAME_EDGE)
        if not self.region[2] or not self.region[3]:
            raise ValueError("empty_visual_region")


@dataclass(frozen=True)
class VisualCue:
    id: str
    point: Point
    frame_sha256: str
    sample_width: int
    sample_height: int
    candidate: Visual


@dataclass(frozen=True)
class Scene:
    span: Span
    sample_points: tuple[Point, ...]
    boundary_basis: str = "sampled_visual_change"


@dataclass(frozen=True)
class Chapter:
    span: Span
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class Correction:
    asset_id: str
    cue_id: str
    revision: str
    span: Span
    text: str
    glossary: tuple[tuple[str, str], ...]
    previous: str | None = None

    def __post_init__(self) -> None:
        digest(self.asset_id)
        digest(self.cue_id)
        if self.previous is not None:
            digest(self.previous)
        text(self.revision, limit=80)
        Speech(0, 1, self.text)
        if len(self.glossary) > 32:
            raise ValueError("glossary_limit")
        for before, after in self.glossary:
            text(before, limit=80)
            text(after, limit=80)
            if before == after:
                raise ValueError("unchanged_glossary_term")

    def claim(self) -> ClaimRevision:
        fingerprint = stable_id("media-correction-v1", canonical(asdict(self)))
        return ClaimRevision(RevisionKey("media-correction", self.cue_id, fingerprint), self.text, ClaimKind.FACT,
                             ClaimScope.TECHNICAL, limitations=fingerprint, supersedes=self.previous)


@dataclass(frozen=True)
class Timeline:
    asset: Asset
    metadata: Metadata
    positions: tuple[Point, ...]
    audio: tuple[AudioCue, ...]
    visual: tuple[VisualCue, ...]
    scenes: tuple[Scene, ...]
    chapters: tuple[Chapter, ...]
    speech_adapter: str | None
    vision_adapter: str | None


class Decoder(Protocol):
    def probe(self, raw: bytes) -> Metadata: ...
    def frames(self, raw: bytes, metadata: Metadata, limit: int) -> tuple[Frame, ...]: ...
    def audio(self, raw: bytes, metadata: Metadata) -> PCM | None: ...


class ASR(Protocol):
    @property
    def label(self) -> str: ...
    def transcribe(self, audio: PCM) -> tuple[Speech, ...]: ...


class Vision(Protocol):
    @property
    def label(self) -> str: ...
    def observe(self, frame: Frame) -> tuple[Visual, ...]: ...
