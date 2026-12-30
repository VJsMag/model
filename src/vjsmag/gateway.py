"""Bounded deterministic local fallback; external providers are not implemented."""
from dataclasses import dataclass
from .retrieval import Context, Hit, allowed


@dataclass(frozen=True)
class Answer:
    status: str
    candidate: str
    cited_ids: tuple[str, ...]
    route: str = "extractive-v1"


def answer(hits: tuple[Hit, ...], context: Context, *, task: str = "text",
           max_chars: int = 4000, destination: str = "local") -> Answer:
    if destination != "local":
        return Answer("denied", "", ())
    if task != "text":
        return Answer("unsupported_modality", "", ())
    if not 1 <= max_chars <= 16000:
        return Answer("invalid_budget", "", ())
    result: list[str] = []
    ids: list[str] = []
    used = 0
    for hit in hits:
        if not (allowed(hit.evidence, context, "retrieve") and allowed(hit.evidence, context, "infer")):
            # Mixed-scope requests are not partially routed.
            return Answer("denied", "", ())
        if hit.claim.version is not None and hit.claim.version != hit.evidence.version:
            return Answer("invalid_version", "", ())
        passage = hit.evidence.passage
        used += len(passage) + (2 if result else 0)
        if used > max_chars:
            return Answer("budget_exceeded", "", ())
        result.append(passage)
        ids.append(hit.evidence.id)
    if not result:
        return Answer("abstain", "", ())
    return Answer("extractive_candidate", "\n\n".join(result), tuple(ids))
