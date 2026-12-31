"""Reviewed metadata and exact locators for the local multimodal index."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from hashlib import sha256
import re
from typing import Any

from ._journal_store import encode
from .lineage import RevisionKey, text
from .rights import MediaKind


def keys(raw: object, required: str) -> dict[str, Any]:
    if type(raw) is not dict or set(raw) != set(required.split()):
        raise ValueError("invalid_multimodal_fields")
    return raw


def digest_value(value: object) -> None:
    if type(value) is not str or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ValueError("invalid_multimodal_digest")


class Modality(StrEnum):
    DOCUMENT = "document"
    IMAGE = "image"
    DIAGRAM = "diagram"
    AUDIO = "audio_feature"
    FRAME = "video_frame"
    CAPTION = "caption"
    OBSERVATION = "timed_observation"


class Channel(StrEnum):
    TEXT = "text"
    VISUAL = "visual"
    AUDIO = "audio"


PICTURES = frozenset({Modality.IMAGE, Modality.DIAGRAM})
VISUAL = PICTURES | {Modality.FRAME}
_TIMELINE = frozenset({MediaKind.RECORDING, MediaKind.FOOTAGE, MediaKind.ORIGINAL_FILE, MediaKind.DERIVATIVE})
MEDIA_KINDS = {
    Modality.IMAGE: frozenset({MediaKind.ARTWORK, MediaKind.DERIVATIVE, MediaKind.ORIGINAL_FILE, MediaKind.PUBLICATION}),
    Modality.DIAGRAM: frozenset({MediaKind.ARTWORK, MediaKind.DERIVATIVE, MediaKind.ORIGINAL_FILE, MediaKind.PUBLICATION}),
    Modality.FRAME: _TIMELINE,
    Modality.AUDIO: _TIMELINE | {MediaKind.SOUNDTRACK, MediaKind.MUSIC},
    Modality.CAPTION: frozenset({MediaKind.CAPTIONS, MediaKind.TRANSCRIPT}),
    Modality.OBSERVATION: _TIMELINE,
}


def integer(value: object, minimum: int, maximum: int) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("invalid_multimodal_integer")


@dataclass(frozen=True)
class Region:
    width: int
    height: int
    x0: int
    y0: int
    x1: int
    y1: int

    def __post_init__(self) -> None:
        integer(self.width, 1, 32768)
        integer(self.height, 1, 32768)
        integer(self.x0, 0, self.width - 1)
        integer(self.y0, 0, self.height - 1)
        integer(self.x1, self.x0 + 1, self.width)
        integer(self.y1, self.y0 + 1, self.height)


@dataclass(frozen=True)
class Interval:
    stream: int
    start_tick: int
    end_tick: int
    numerator: int
    denominator: int
    frame_ordinal: int | None = None

    def __post_init__(self) -> None:
        integer(self.stream, 0, 255)
        integer(self.start_tick, -(2**53), 2**53 - 1)
        integer(self.end_tick, self.start_tick + 1, 2**53)
        integer(self.numerator, 1, 1_000_000_000)
        integer(self.denominator, 1, 1_000_000_000)
        base = Fraction(self.numerator, self.denominator)
        object.__setattr__(self, "numerator", base.numerator)
        object.__setattr__(self, "denominator", base.denominator)
        if self.frame_ordinal is not None:
            integer(self.frame_ordinal, 0, 2**53)


@dataclass(frozen=True)
class Feature:
    name: str
    value: int | float
    unit: str

    def __post_init__(self) -> None:
        text(self.name, limit=64)
        text(self.unit, limit=32)
        if type(self.value) not in (int, float) or not -1e12 <= self.value <= 1e12:
            raise ValueError("invalid_multimodal_feature")


@dataclass(frozen=True)
class Observation:
    key: RevisionKey
    source: RevisionKey
    component: RevisionKey
    snapshot_sha256: str
    modality: Modality
    description: str
    tags: tuple[str, ...]
    region: Region | None = None
    interval: Interval | None = None
    features: tuple[Feature, ...] = ()
    supersedes: str | None = None

    def __post_init__(self) -> None:
        digest_value(self.snapshot_sha256)
        if type(self.modality) is not Modality or self.modality not in MEDIA_KINDS:
            raise ValueError("invalid_observation_modality")
        text(self.description, limit=1024)
        if type(self.tags) is not tuple or len(self.tags) > 16:
            raise ValueError("invalid_observation_tags")
        for tag in self.tags:
            text(tag, limit=64)
        if len(set(self.tags)) != len(self.tags):
            raise ValueError("duplicate_observation_tag")
        if self.supersedes is not None:
            text(self.supersedes, limit=256)
        if self.modality in VISUAL:
            if type(self.region) is not Region:
                raise ValueError("visual_region_required")
        elif self.region is not None and (self.modality is not Modality.OBSERVATION or type(self.region) is not Region):
            raise ValueError("unexpected_visual_region")
        if self.modality in PICTURES:
            if self.interval is not None:
                raise ValueError("unexpected_media_interval")
        elif type(self.interval) is not Interval:
            raise ValueError("media_interval_required")
        elif (self.interval.frame_ordinal is not None) != (self.modality is Modality.FRAME):
            raise ValueError("frame_ordinal_required_only_for_frames")
        if (type(self.features) is not tuple or len(self.features) > 12
                or any(type(feature) is not Feature for feature in self.features)
                or len({feature.name for feature in self.features}) != len(self.features)
                or (self.features and self.modality is not Modality.AUDIO)):
            raise ValueError("invalid_media_features")
        object.__setattr__(self, "tags", tuple(sorted(self.tags)))
        object.__setattr__(self, "features", tuple(sorted(self.features, key=lambda feature: feature.name)))


def _key(raw: Any) -> RevisionKey:
    return RevisionKey(**keys(raw, "namespace identifier revision"))


def observation(raw: object) -> Observation:
    row = keys(raw, "key source component snapshot_sha256 modality description tags region interval features supersedes")
    if type(row["tags"]) is not list and type(row["tags"]) is not tuple:
        raise ValueError("observation_tags_array_required")
    if type(row["features"]) is not list and type(row["features"]) is not tuple:
        raise ValueError("observation_features_array_required")
    if len(row["features"]) > 12:
        raise ValueError("observation_feature_limit")
    return Observation(
        _key(row["key"]), _key(row["source"]), _key(row["component"]), row["snapshot_sha256"],
        Modality(row["modality"]), row["description"], tuple(row["tags"]),
        Region(**keys(row["region"], "width height x0 y0 x1 y1")) if row["region"] is not None else None,
        Interval(**keys(row["interval"], "stream start_tick end_tick numerator denominator frame_ordinal"))
        if row["interval"] is not None else None,
        tuple(Feature(**keys(feature, "name value unit")) for feature in row["features"]), row["supersedes"],
    )


@dataclass(frozen=True)
class Vector:
    model_sha256: str
    space: str
    channel: Channel
    values: tuple[float, ...]

    def __post_init__(self) -> None:
        digest_value(self.model_sha256)
        text(self.space, limit=64)
        if type(self.channel) is not Channel or type(self.values) is not tuple or not 1 <= len(self.values) <= 1024:
            raise ValueError("invalid_embedding_shape")
        if any(type(value) not in (int, float) or not -1e6 <= value <= 1e6 for value in self.values):
            raise ValueError("invalid_embedding_values")
        if not any(self.values):
            raise ValueError("zero_embedding")

    @property
    def signature(self) -> tuple[str, str, int]:
        return self.model_sha256, self.space, len(self.values)


def vectors(raw: object) -> tuple[Vector, ...]:
    if type(raw) is not list or len(raw) > 3:
        raise ValueError("embedding_bundle_limit")
    out = []
    for value in raw:
        row = keys(value, "model_sha256 space channel values")
        if type(row["values"]) is not list or not 1 <= len(row["values"]) <= 1024:
            raise ValueError("invalid_embedding_shape")
        out.append(Vector(row["model_sha256"], row["space"], Channel(row["channel"]), tuple(row["values"])))
    if len({(item.signature, item.channel) for item in out}) != len(out):
        raise ValueError("duplicate_embedding")
    return tuple(out)


def commitment(data: object) -> str:
    return sha256(encode(data).encode()).hexdigest()
