"""Bounded local excerpts and a separately authorized public export."""

from dataclasses import dataclass

from .authority import Context
from .evidence import Hit
from .retrieval import MAX_HITS

LOCAL_ACTIONS = ("index", "retrieve", "infer")


@dataclass(frozen=True)
class Answer:
    status: str
    candidate: str = ""
    cited_ids: tuple[str, ...] = ()
    route: str = "extractive-v1"


def _excerpt(hits: tuple[Hit, ...], max_chars: int, *, status: str, route: str) -> Answer:
    passages: dict[str, str] = {}
    used = 0
    for hit in hits:
        key = hit.evidence.id
        if key in passages:
            continue
        passage = hit.evidence.passage
        used += len(passage) + (2 if passages else 0)
        if used > max_chars:
            return Answer("budget_exceeded")
        passages[key] = passage
    return Answer(status, "\n\n".join(passages.values()), tuple(passages), route)


def answer(hits: tuple[Hit, ...], context: Context, *, task: str = "text",
           max_chars: int = 4000, destination: str = "local") -> Answer:
    if destination != "local":
        return Answer("denied")
    if task != "text":
        return Answer("unsupported_modality")
    if type(max_chars) is not int or not 1 <= max_chars <= 16000 or len(hits) > MAX_HITS:
        return Answer("invalid_budget")
    if not hits:
        return Answer("abstain")
    with context.authority.snapshot():
        if not context.authority.verify_hits(context, hits, LOCAL_ACTIONS):
            return Answer("denied")
        result = _excerpt(hits, max_chars, status="extractive_candidate", route="extractive-v1")
        return result if context.authority.verify_hits(context, hits, LOCAL_ACTIONS) else Answer("denied")


def export_evidence(hits: tuple[Hit, ...], context: Context) -> Answer:
    """Prepare a fresh, cited public excerpt for review. There is no publishing sink."""
    with context.authority.snapshot():
        baseline = answer(hits, context)
        if baseline.status != "extractive_candidate":
            return baseline
        if not context.authority.verify_hits(
            context, hits, ("export",), "public_export", also_local=LOCAL_ACTIONS,
        ):
            return Answer("denied")
        return Answer("public_export_candidate", baseline.candidate, baseline.cited_ids)
