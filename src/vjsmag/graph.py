"""Reviewed graph edges over current, trusted claims and evidence."""

from dataclasses import dataclass

from .authority import Context
from .evidence import Hit


@dataclass(frozen=True, order=True)
class Edge:
    subject: str
    predicate: str
    object: str
    evidence_id: str


@dataclass(frozen=True)
class GraphApproval:
    edge: Edge
    claim_digest: str


def materialize(
    nodes: frozenset[str], edges: tuple[Edge, ...], hits: tuple[Hit, ...], context: Context,
) -> tuple[Edge, ...]:
    authority = context.authority
    with authority.snapshot():
        if not authority.verify_hits(context, hits, ("retrieve",)):
            return ()
        claim_digests = {(hit.evidence.id, hit.claim.digest) for hit in hits}
        return tuple(sorted({
            approval.edge for approval in authority.graph_approvals if approval.edge in edges
            and approval.edge.subject in nodes and approval.edge.object in nodes
            and (approval.edge.evidence_id, approval.claim_digest) in claim_digests
        }))
