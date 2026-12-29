"""Immutable evidence and explicit, independently supplied review decisions."""
from dataclasses import dataclass
from hashlib import sha256
import json


def stable_id(*parts: str) -> str:
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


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
class Review:
    claim_id: str
    evidence_id: str
    verdict: str
    human_reviewed: bool
    reviewer: str


@dataclass(frozen=True)
class Claim:
    id: str
    text: str
    kind: str
    version: str | None = None


def verdict(claim: Claim, evidence: dict[str, Evidence], reviews: tuple[Review, ...],
            revoked: frozenset[str] = frozenset()) -> tuple[str, tuple[str, ...]]:
    relevant = [r for r in reviews if r.claim_id == claim.id and r.human_reviewed
                and r.reviewer and r.evidence_id in evidence
                and evidence[r.evidence_id].source_ref not in revoked
                and evidence[r.evidence_id].locator.strip()
                and (claim.version is None or evidence[r.evidence_id].version == claim.version)]
    states = {r.verdict for r in relevant}
    if "contradicted" in states:
        return ("conflict" if "supported" in states else "contradicted", ())
    if states != {"supported"}:
        return "insufficient_evidence", ()
    return "supported", tuple(sorted({r.evidence_id for r in relevant}))
