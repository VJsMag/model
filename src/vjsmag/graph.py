"""Reviewed graph edges over source evidence; no inferred credit."""
from dataclasses import dataclass
from .retrieval import Context, allowed
from .evidence import Evidence


@dataclass(frozen=True, order=True)
class Edge:
    subject: str
    predicate: str
    object: str
    evidence_id: str


def materialize(nodes: frozenset[str], edges: tuple[Edge,...],
                evidence: dict[str,Evidence], context: Context,
                approved_edge_ids: frozenset[Edge]) -> tuple[Edge,...]:
    return tuple(sorted({e for e in edges if e in approved_edge_ids and e.subject in nodes
                         and e.object in nodes and e.evidence_id in evidence
                         and evidence[e.evidence_id].id==e.evidence_id
                         and allowed(evidence[e.evidence_id],context,"retrieve")}))
