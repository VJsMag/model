"""Chronology and comparative criticism over a fresh, rights-scoped journal snapshot."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from itertools import combinations, islice
from typing import Literal

from .culture_graph import CultureGraph, Proof
from .culture_types import ACTORS, Node, NodeKind, lookup_key
from .decision_journal import AuthorizedClaim, Citation, DecisionJournal
from .history_types import (
    AUTHORITIES, Axis, Context, Credit, DateRole, EntityRef, HistoricalDate, Influence, Promotion, Reading,
    ResearchAssertion, SourceRole, Terminology, Topic, TranslationNote,
)
from .lineage import ClaimRevision, RevisionKey
from .rights import RightsRequest, RightsScope, Use

MAX_ASSERTIONS = 4096


@dataclass(frozen=True)
class HistoryProof:
    assertion: ResearchAssertion
    citation: Citation
    reviewed_on: date | None
    references: tuple[Proof[Node], ...]
    contradictions: tuple[Citation, ...]


@dataclass(frozen=True)
class TimelineEntry:
    subject: EntityRef
    slot: str
    role: DateRole
    status: Literal["single_report", "multiple_reports", "disputed"]
    reports: tuple[HistoryProof, ...]


@dataclass(frozen=True)
class IdentityResult:
    status: Literal["unavailable", "unique", "ambiguous"]
    candidates: tuple[Proof[Node], ...]


@dataclass(frozen=True)
class Perspectives:
    axis: Axis
    readings: tuple[HistoryProof, ...]


@dataclass(frozen=True)
class Comparison:
    subjects: tuple[Proof[Node], ...]
    perspectives: tuple[Perspectives, ...]
    contexts: tuple[HistoryProof, ...]
    terminology: tuple[HistoryProof, ...]
    translations: tuple[HistoryProof, ...]
    credit_reports: tuple[HistoryProof, ...]
    promotion: tuple[HistoryProof, ...]


def _revision_heads(records: tuple[ResearchAssertion, ...]) -> tuple[ResearchAssertion, ...]:
    groups: dict[str, list[ResearchAssertion]] = defaultdict(list)
    for record in records:
        groups[record.id].append(record)
    heads = []
    for group in groups.values():
        versions = {row.revision for row in group}
        successors = {row.previous: row for row in group}
        if len(versions) != len(group) or len(successors) != len(group) or None not in successors:
            raise ValueError("invalid_history_revision_chain")
        current = root = successors[None]
        visited = set()
        while current.revision not in visited:
            if current.subject.id != root.subject.id or type(current.observation) is not type(root.observation):
                break
            visited.add(current.revision)
            if current.revision not in successors:
                break
            current = successors[current.revision]
        if len(visited) != len(group):
            raise ValueError("invalid_history_revision_chain")
        heads.append(current)
    return tuple(sorted(heads, key=lambda row: row.id))


def _prove(
    row: ResearchAssertion, decision: AuthorizedClaim, nodes: Mapping[EntityRef, Proof[Node]],
) -> HistoryProof | None:
    if decision.status not in {"supported", "conflict"} or any(ref not in nodes for ref in row.references()):
        return None
    agent = nodes[row.attributed_to].record if row.attributed_to else None
    if row.source_role is SourceRole.TESTIMONY and (agent is None or agent.kind not in ACTORS):
        return None
    if isinstance(row.observation, Credit) and nodes[row.observation.contributor].record.kind not in ACTORS:
        return None
    if isinstance(row.observation, Context) and nodes[row.observation.local_context].record.kind not in {
        NodeKind.HISTORICAL_CONTEXT, NodeKind.INSTITUTION, NodeKind.MOVEMENT, NodeKind.TECHNOLOGY, NodeKind.VENUE,
    }:
        return None
    for item in decision.support:
        citation = item.citation
        if (citation.evidence_id == row.evidence_id and citation.source == row.source
                and citation.authority in AUTHORITIES[row.source_role]):
            return HistoryProof(row, citation, decision.reviewed_on, tuple(nodes[ref] for ref in dict.fromkeys(row.references())),
                                tuple(item.citation for item in decision.contradictions))
    return None


class HistoryResearch:
    """Candidate catalogue. Each query verifies named records, claims and grants together."""

    def __init__(self, graph: CultureGraph, assertions: Iterable[ResearchAssertion]) -> None:
        rows = tuple(islice(assertions, MAX_ASSERTIONS + 1))
        if len(rows) > MAX_ASSERTIONS:
            raise ValueError("too_many_history_assertions")
        self.records = tuple(sorted(rows, key=lambda row: (row.id, row.revision)))
        self._by_revision = {(row.id, row.revision): row for row in rows}
        self._nodes = {EntityRef.from_node(node): node for node in graph.heads if isinstance(node, Node)}
        self._heads = _revision_heads(rows)

    def claim(self, row: ResearchAssertion) -> ClaimRevision:
        """Expected immutable claim for a trusted operator to admit and review."""
        if self._by_revision.get((row.id, row.revision)) != row:
            raise ValueError("assertion_outside_history_catalogue")
        previous = self._by_revision[row.id, row.previous] if row.previous else None
        return row.claim(supersedes=previous.claim().key.revision if previous else None)

    def _snapshot(
        self, journal: DecisionJournal, scope: RightsScope, requests: Mapping[RevisionKey, RightsRequest],
        subjects: tuple[EntityRef, ...], rows: tuple[ResearchAssertion, ...],
    ) -> tuple[dict[EntityRef, Proof[Node]], tuple[HistoryProof, ...]]:
        if scope.use is not Use.VIEW:
            raise PermissionError("history_view_scope_required")
        refs = tuple(sorted(set(subjects).union(ref for row in rows for ref in row.references()),
                            key=lambda ref: (ref.id, ref.node_digest)))
        keys = tuple(ref for ref in refs if ref in self._nodes)
        claims = tuple(self._nodes[ref].claim() for ref in keys) + tuple(self.claim(row) for row in rows)
        decisions = journal.authorized_claims(claims, scope, requests)
        nodes = {
            ref: Proof(self._nodes[ref], tuple(item.citation for item in decision.support), decision.reviewed_on)
            for ref, decision in zip(keys, decisions[:len(keys)], strict=True)
            if decision.status == "supported"
        }
        proofs = tuple(proof for row, decision in zip(rows, decisions[len(keys):], strict=True)
                       if (proof := _prove(row, decision, nodes)) is not None)
        return nodes, proofs

    def identify(
        self, journal: DecisionJournal, scope: RightsScope, requests: Mapping[RevisionKey, RightsRequest],
        spelling: str, *, on: date | None = None,
    ) -> IdentityResult:
        """Search names without propagating claims across aliases or homonyms."""
        normalized = lookup_key(spelling)
        candidates = tuple(ref for ref, node in self._nodes.items() if any(
            lookup_key(name.spelling) == normalized and (on is None or name.during is None or name.during.contains(on))
            for name in node.names
        ))
        nodes, _ = self._snapshot(journal, scope, requests, candidates, ())
        matches = tuple(nodes.values())
        return IdentityResult("unavailable" if not matches else "unique" if len(matches) == 1 else "ambiguous", matches)

    def chronology(
        self, journal: DecisionJournal, scope: RightsScope, requests: Mapping[RevisionKey, RightsRequest],
        subject: EntityRef, *, topic: Topic | None = None,
    ) -> tuple[TimelineEntry, ...]:
        """Keep date roles separate and cite every authorized alternative."""
        rows = tuple(row for row in self._heads if row.subject == subject and isinstance(row.observation, HistoricalDate)
                     and (topic is None or row.topic is topic))
        _, proofs = self._snapshot(journal, scope, requests, (subject,), rows)
        groups: dict[tuple[str, DateRole], list[tuple[HistoricalDate, HistoryProof]]] = defaultdict(list)
        for proof in proofs:
            observation = proof.assertion.observation
            if isinstance(observation, HistoricalDate):
                groups[observation.slot, observation.role].append((observation, proof))
        entries = []
        for (slot, role), reports in groups.items():
            disputed = any(report.contradictions for _, report in reports) or any(
                not left.during.overlaps(right.during) for (left, _), (right, _) in combinations(reports, 2)
            )
            starts = [item.during.start for item, _ in reports if item.during.start is not None]
            entry = TimelineEntry(subject, slot, role, "disputed" if disputed else (
                "single_report" if len(reports) == 1 else "multiple_reports"
            ), tuple(report for _, report in reports))
            entries.append((min(starts, default=date.max), slot, role, entry))
        return tuple(entry for _, _, _, entry in sorted(entries, key=lambda item: item[:3]))

    def influences(
        self, journal: DecisionJournal, scope: RightsScope, requests: Mapping[RevisionKey, RightsRequest],
        subject: EntityRef, *, precursor: EntityRef | None = None,
    ) -> tuple[HistoryProof, ...]:
        """Return attributed evidence, with the basis and any authorized contradictions."""
        rows = tuple(row for row in self._heads if row.subject == subject and isinstance(row.observation, Influence)
                     and (precursor is None or row.observation.precursor == precursor))
        _, proofs = self._snapshot(journal, scope, requests, (subject,), rows)
        return proofs

    def compare(
        self, journal: DecisionJournal, scope: RightsScope, requests: Mapping[RevisionKey, RightsRequest],
        subjects: Iterable[EntityRef], *, topic: Topic,
    ) -> Comparison:
        """Group readings by question and preserve differences in source and region."""
        requested = tuple(islice(subjects, 17))
        if not 1 <= len(requested) <= 16:
            raise ValueError("invalid_history_comparison_size")
        selected = tuple(dict.fromkeys(requested))
        rows = tuple(row for row in self._heads if row.subject in selected and row.topic is topic
                     and not isinstance(row.observation, (HistoricalDate, Influence)))
        nodes, proofs = self._snapshot(journal, scope, requests, selected, rows)
        perspectives: dict[Axis, list[HistoryProof]] = defaultdict(list)
        for proof in proofs:
            if isinstance(observation := proof.assertion.observation, Reading):
                perspectives[observation.axis].append(proof)

        def select(kind: type[Context | Terminology | TranslationNote | Credit | Promotion]) -> tuple[HistoryProof, ...]:
            return tuple(proof for proof in proofs if isinstance(proof.assertion.observation, kind))

        return Comparison(tuple(nodes[ref] for ref in selected if ref in nodes),
                          tuple(Perspectives(axis, tuple(items)) for axis, items in sorted(perspectives.items())),
                          select(Context), select(Terminology), select(TranslationNote), select(Credit), select(Promotion))
