"""Bounded evidence values and immutable review bindings."""

import json
import math
from dataclasses import dataclass
from hashlib import sha256
from typing import Never

MAX_EVIDENCE_BYTES = 8192
MAX_CLAIM_BYTES = 1024


def stable_id(*parts: str) -> str:
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def bounded_text(value: object, max_bytes: int) -> bool:
    if type(value) is not str or len(value) > max_bytes or not value.strip() or "\x00" in value:
        return False
    try:
        return len(value.encode("utf-8")) <= max_bytes
    except UnicodeError:
        return False


def strict_json(raw: bytes, max_bytes: int) -> object:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate_key")
            result[key] = value
        return result

    def finite(token: str) -> float:
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("nonfinite_number")
        return value

    def invalid_constant(_: str) -> Never:
        raise ValueError("nonfinite_number")

    if type(raw) is not bytes or len(raw) > max_bytes:
        raise ValueError("input_limit")
    return json.loads(
        raw.decode("utf-8"), object_pairs_hook=unique, parse_float=finite, parse_constant=invalid_constant
    )


@dataclass(frozen=True)
class Evidence:
    source_ref: str
    revision: str
    locator: str
    passage: str
    access: str
    version: str | None = None

    @property
    def id(self) -> str:
        return stable_id(self.source_ref, self.revision, self.locator, self.passage, self.access, self.version or "")


@dataclass(frozen=True)
class Claim:
    id: str
    text: str
    kind: str
    version: str | None = None

    def valid(self) -> bool:
        return (
            bounded_text(self.id, 128)
            and bounded_text(self.text, MAX_CLAIM_BYTES)
            and bounded_text(self.kind, 128)
            and (self.version is None or bounded_text(self.version, 128))
        )

    @property
    def digest(self) -> str:
        return stable_id("claim-v1", self.id, self.text, self.kind, self.version or "")


@dataclass(frozen=True)
class Review:
    claim_digest: str
    evidence_id: str
    evidence_revision: str
    verdict: str
    reviewer: str


@dataclass(frozen=True, eq=False)
class Hit:
    claim: Claim
    evidence: Evidence


def verdict(claim: Claim, evidence: dict[str, Evidence], reviews: tuple[Review, ...],
            revoked: frozenset[str] = frozenset()) -> tuple[str, tuple[str, ...]]:
    """Evaluate the exact current claim against operator-recorded reviews."""
    if not claim.valid():
        return "insufficient_evidence", ()
    relevant = tuple(review for review in reviews if review.claim_digest == claim.digest)
    for review in relevant:
        source = evidence.get(review.evidence_id)
        if (
            source is None or source.id != review.evidence_id
            or source.revision != review.evidence_revision or source.source_ref in revoked
            or not source.locator.strip()
            or (claim.version is not None and claim.version != source.version)
        ):
            return "insufficient_evidence", ()
    states = {review.verdict for review in relevant}
    if states == {"supported", "contradicted"}:
        return "conflict", ()
    if states == {"contradicted"}:
        return "contradicted", ()
    if states != {"supported"}:
        return "insufficient_evidence", ()
    return "supported", tuple(sorted({review.evidence_id for review in relevant}))
