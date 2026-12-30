import json
from datetime import datetime, timedelta, timezone

from .authority import Authority, SourceAuthority
from .evidence import Claim, Evidence
from .gateway import answer
from .policy import Grant
from .retrieval import search


def synthetic_demo() -> dict:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    evidence = Evidence(
        "synthetic-demo", "v1", "section 1", "Synthetic routing slate example.", "internal", "1",
    )
    claim = Claim("demo-claim", "Synthetic routing slate example.", "fact", "1")
    principal = "synthetic-editor"
    grants = tuple(
        Grant(evidence.source_ref, evidence.revision, principal, "editor", "demo", action,
              now + timedelta(days=1), True)
        for action in ("intake", "review", "index", "retrieve", "infer")
    )
    authority = Authority({principal: "editor"}, grants=grants, clock=lambda: now)
    authority.set_source(SourceAuthority(
        evidence.source_ref, evidence.revision, evidence.access, frozenset({evidence.id}),
    ))
    context = authority.context(principal, "demo")
    authority.register_claim(claim)
    raw = json.dumps({
        "locator": evidence.locator, "passage": evidence.passage, "version": evidence.version,
    }).encode()
    admitted = authority.intake(context, evidence.source_ref, evidence.revision, raw)
    if admitted is not None:
        authority.record_review(context, claim, admitted.id, "supported")
    hits = search("routing slate", (claim,), context)
    initial = answer(hits, context)
    hosted = answer(hits, context, destination="hosted")
    authority.revoke_source(evidence.source_ref)
    return {
        "synthetic": True,
        "initial_status": initial.status,
        "citation_count": len(initial.cited_ids),
        "revoked_status": answer(hits, context).status,
        "revoked_retrieval_count": len(search("routing slate", (claim,), context)),
        "hosted_status": hosted.status,
    }
