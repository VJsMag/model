"""Proposal-only editorial tools. No publication or automated editorial clearance."""
from dataclasses import dataclass
from .gateway import answer
from .retrieval import Hit, Context


@dataclass(frozen=True)
class Brief:
    status: str
    topic: str
    evidence_ids: tuple[str,...]
    open_questions: tuple[str,...]


def brief(topic: str, hits: tuple[Hit,...], context: Context) -> Brief:
    with context.authority.snapshot():
        result = answer(hits, context)
        if result.status != "extractive_candidate":
            return Brief("research_required", topic, (), ("Which primary source supports the premise?",))
        return Brief("proposal_only", topic, result.cited_ids,
                     ("What is the exact edition or revision?", "Which credits are independently confirmed?"))


def exact_quote(quote: str, hit: Hit, context: Context) -> str:
    with context.authority.snapshot():
        if not quote.strip() or not context.authority.verify_hits(context, (hit,), ("retrieve", "quote")):
            return "insufficient_evidence"
        return "literal_match_requires_editor" if quote in hit.evidence.passage else "not_literal_match"


@dataclass(frozen=True)
class Draft:
    revision: str
    text: str
    cited_ids: tuple[str,...]
    prior_revision: str | None = None

    def revise(self, new_revision: str, text: str) -> "Draft":
        if not new_revision or new_revision==self.revision:
            raise ValueError("new_revision_required")
        # No inherited citations or approvals after a text change.
        return Draft(new_revision,text,(),self.revision)
