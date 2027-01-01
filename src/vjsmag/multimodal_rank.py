"""Deterministic lexical, optional vector fusion and modality-aware reranking."""

from dataclasses import dataclass
from enum import StrEnum
from math import hypot
import re
from typing import TypeAlias

from .lineage import text
from .multimodal_types import Channel, Modality, Vector, integer, keys, vectors
from .retrieval import normalize


Ref: TypeAlias = tuple[Modality, str]
_STOP = frozenset("a an and are as at by for from in is me of on or that the to under was were with".split())


class Mode(StrEnum):
    METADATA = "metadata"
    HYBRID = "hybrid"
    BALANCED = "balanced"


@dataclass(frozen=True)
class Query:
    text: str
    modalities: tuple[Modality, ...] = ()
    vectors: tuple[Vector, ...] = ()
    mode: Mode = Mode.METADATA
    limit: int = 5

    def __post_init__(self) -> None:
        text(self.text, limit=1024)
        integer(self.limit, 1, 25)
        if (type(self.mode) is not Mode or type(self.modalities) is not tuple
                or len(self.modalities) > len(Modality) or any(type(kind) is not Modality for kind in self.modalities)
                or len(set(self.modalities)) != len(self.modalities)):
            raise ValueError("invalid_multimodal_query")
        if (type(self.vectors) is not tuple or len(self.vectors) > 3 or any(type(v) is not Vector for v in self.vectors)
                or len({(v.signature, v.channel) for v in self.vectors}) != len(self.vectors)
                or (self.mode is Mode.METADATA and self.vectors)):
            raise ValueError("invalid_multimodal_query_vectors")


def query(raw: object) -> Query:
    row = keys(raw, "text modalities vectors mode limit")
    if type(row["modalities"]) is not list or len(row["modalities"]) > len(Modality):
        raise ValueError("invalid_multimodal_filter")
    return Query(row["text"], tuple(Modality(kind) for kind in row["modalities"]), vectors(row["vectors"]),
                 Mode(row["mode"]), row["limit"])


def fts_expression(value: str) -> str:
    words = (word for word in re.findall(r"[^\W_]+", normalize(value)) if word not in _STOP)
    return " OR ".join(f'"{word}"' for word in tuple(dict.fromkeys(words))[:32])


def _cosine(left: Vector, right: Vector) -> float:
    x, y = left.values, right.values
    left_norm, right_norm = hypot(*x), hypot(*y)
    return sum((a / left_norm) * (b / right_norm) for a, b in zip(x, y, strict=True))


def rank(request: Query, lexical: tuple[Ref, ...], available: dict[Ref, tuple[Vector, ...]]) -> list[Ref]:
    if request.mode is Mode.METADATA:
        return list(lexical[:request.limit])
    scores = {ref: 1 / (15 + i) for i, ref in enumerate(lexical, 1)}
    for probe in request.vectors:
        similarities = {}
        for ref, bundle in available.items():
            matching = (candidate for candidate in bundle if candidate.signature == probe.signature and
                        (probe.channel is Channel.TEXT or candidate.channel is probe.channel))
            similarity = max((_cosine(probe, candidate) for candidate in matching), default=-1.0)
            if similarity >= .23:
                similarities[ref] = similarity
        for position, ref in enumerate(sorted(similarities, key=lambda ref: (-similarities[ref], ref)), 1):
            scores[ref] = scores.get(ref, 0.) + similarities[ref] / (15 + position)
    ordered = sorted(scores, key=lambda ref: (-scores[ref], ref))
    if request.mode is Mode.HYBRID or not ordered:
        return ordered[:request.limit]
    # Expose different modalities early when their retrieval scores are comparable.
    seen: set[Modality] = set()
    first, rest = [], []
    for ref in ordered:
        if ref[0] not in seen and scores[ref] >= scores[ordered[0]] * .55:
            seen.add(ref[0])
            first.append(ref)
        else:
            rest.append(ref)
    return (first + rest)[:request.limit]
