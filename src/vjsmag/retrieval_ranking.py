"""Offline lexical normalization and pluggable local ranking contracts."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
import unicodedata
from typing import Protocol

MAX_DIMENSIONS = 1024
MAX_QUERY_BYTES = 1024


def normalize(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(char))


def words(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", normalize(text)))


def identifiers(text: str) -> frozenset[str]:
    literals = re.findall(r"[^\W_]+(?:[._:+/\-][^\W_]+)*", normalize(text))
    return frozenset(
        value for value in literals if len(value) <= 128 and any(c.isdigit() for c in value) and (
            any(c.isalpha() for c in value) or "." in value or ":" in value
        )
    )


def mask_identifier(value: str) -> str:
    return "key" + value.encode().hex()


def aliases(text: str) -> str:
    return " ".join(words(text))


class LocalEmbedder(Protocol):
    fingerprint: str
    dimensions: int

    def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]: ...


@dataclass(frozen=True)
class RerankPassage:
    link: str
    text: str


class LocalReranker(Protocol):
    def score(self, query: str, passages: tuple[RerankPassage, ...]) -> tuple[float, ...]: ...


def embeddings(adapter: LocalEmbedder, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
    size = adapter.dimensions
    if type(size) is not int or not 1 <= size <= MAX_DIMENSIONS:
        raise ValueError("invalid_embedding_dimension")
    output = adapter.embed(texts)
    if type(output) is not tuple or len(output) != len(texts):
        raise ValueError("invalid_embeddings")
    normalized = []
    for vector in output:
        if type(vector) is not tuple or len(vector) != size or any(
            type(value) not in (int, float) or not math.isfinite(value) for value in vector
        ):
            raise ValueError("invalid_embeddings")
        length = math.hypot(*vector)
        if not math.isfinite(length):
            raise ValueError("invalid_embeddings")
        normalized.append(tuple(value / length for value in vector) if length else tuple(0.0 for _ in vector))
    return tuple(normalized)


def reciprocal_ranks(*orders: tuple[str, ...]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for order in orders:
        for index, key in enumerate(order, 1):
            scores[key] = scores.get(key, 0.0) + 1 / (60 + index)
    return scores


def lexical_match(query: str) -> str:
    exact = identifiers(query)
    if exact:
        return "identifiers:(" + " AND ".join(mask_identifier(value) for value in sorted(exact)) + ")"
    return " OR ".join('"' + word + '"' for word in dict.fromkeys(words(query)))


def snippet(passage: str, query: str, limit: int = 280) -> tuple[int, int, str]:
    terms = set(words(query))
    match = next(
        (item for item in re.finditer(r"[^\W_]+", passage) if normalize(item.group()) in terms), None,
    )
    start = max(0, match.start() - 70) if match else 0
    end = min(len(passage), start + limit)
    return start, end, passage[start:end]
