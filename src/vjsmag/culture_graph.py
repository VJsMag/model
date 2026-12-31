"""Private, cited cultural graph queries over the current review and rights snapshot."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from itertools import combinations
from urllib.parse import urlsplit, urlunsplit

from .culture_types import (
    ACTORS, CREDIT_PREDICATES, OCCURRENCES, PEOPLE, PERFORMANCE_CREDITS, AssetStatus, Attribution, Identity, IdentityAction, IdentityBasis,
    InterviewTurn, MatchState, Node, NodeKind, Predicate, Preservation, Record, Relation, TurnKind, lookup_key,
)
from .decision_journal import AuthorizedClaim, Citation, DecisionJournal
from .lineage import ClaimRevision, RevisionKey, has_scoped_authority
from .rights import RightsRequest, RightsScope, Use


@dataclass(frozen=True)
class Proof[T: Record]:
    record: T
    citations: tuple[Citation, ...]
    reviewed_on: date | None
    contradictions: tuple[Citation, ...] = ()


@dataclass(frozen=True, order=True)
class QueueItem:
    left: str
    right: str
    reason: str


@dataclass(frozen=True, order=True)
class UnresolvedRecord:
    record_type: str
    id: str
    reason: str


@dataclass(frozen=True)
class ArchiveLead:
    candidate: Proof[Preservation]
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class EventAppearance:
    occurrence: Proof[Node]
    edition_link: Proof[Relation]
    venues: tuple[Proof[Relation], ...]
    credits: tuple[Proof[Relation], ...]
    reported_credits: tuple[Proof[Relation], ...]


@dataclass(frozen=True)
class Coverage:
    story: Proof[Node]
    link: Proof[Relation]
    authors: tuple[Proof[Relation], ...]


@dataclass(frozen=True)
class EditionReport:
    edition: Proof[Node]
    festival: tuple[Proof[Relation], ...]
    venues: tuple[Proof[Relation], ...]
    appearances: tuple[EventAppearance, ...]
    reporting: tuple[Coverage, ...]
    conflicts: tuple[Proof[Relation], ...]
    nodes: tuple[Proof[Node], ...]


def _key(record: Record) -> tuple[str, str, str]:
    return record.record_type, record.id, record.revision


def _series_anchor(record: Record) -> tuple:
    if isinstance(record, Node):
        return (record.kind,)
    if isinstance(record, Relation):
        return record.subject, record.predicate
    if isinstance(record, Identity):
        return record.left, record.right
    if isinstance(record, InterviewTurn):
        return record.interview, record.position, record.kind
    if isinstance(record, Preservation):
        return record.publication, record.form
    raise TypeError("unknown_cultural_record")


def _heads(records: Iterable[Record]) -> tuple[Record, ...]:
    groups: dict[tuple[str, str], list[Record]] = defaultdict(list)
    for record in records:
        groups[record.record_type, record.id].append(record)
    heads = []
    pairs = set()
    for revisions in groups.values():
        versions = {record.revision: record for record in revisions}
        successors = {record.previous: record for record in revisions}
        if len(versions) != len(revisions) or len(successors) != len(revisions) or None not in successors:
            raise ValueError("invalid_cultural_revision_chain")
        current = successors[None]
        anchor = _series_anchor(current)
        visited = set()
        while current.revision not in visited and _series_anchor(current) == anchor:
            visited.add(current.revision)
            if current.revision not in successors:
                break
            current = successors[current.revision]
        if len(visited) != len(revisions):
            raise ValueError("invalid_cultural_revision_chain")
        if isinstance(current, Identity):
            pair = (current.left, current.right)
            if pair in pairs:
                raise ValueError("duplicate_identity_resolution")
            pairs.add(pair)
        heads.append(current)
    return tuple(sorted(heads, key=_key))


def _reference_targets(record: Record) -> tuple[str, ...]:
    if isinstance(record, Relation):
        return record.subject, record.object
    if isinstance(record, Identity):
        return record.left, record.right
    if isinstance(record, InterviewTurn):
        return record.interview, record.speaker
    if isinstance(record, Preservation):
        return (record.publication, record.related_publication) if record.related_publication else (record.publication,)
    return ()


def _valid_types(record: Record, nodes: Mapping[str, Node]) -> bool:
    if isinstance(record, Relation):
        return record.connects(nodes[record.subject].kind, nodes[record.object].kind)
    if isinstance(record, Identity):
        left, right = nodes[record.left].kind, nodes[record.right].kind
        return (left in PEOPLE and right in PEOPLE) or left == right == NodeKind.COLLECTIVE
    if isinstance(record, InterviewTurn):
        return nodes[record.interview].kind is NodeKind.INTERVIEW and nodes[record.speaker].kind in ACTORS
    if isinstance(record, Preservation):
        return all(nodes[item].kind is NodeKind.PUBLICATION for item in _reference_targets(record))
    return True


def _proof[T: Record](record: T, authorization: AuthorizedClaim) -> Proof[T]:
    return Proof(record, tuple(item.citation for item in authorization.support), authorization.reviewed_on,
                 tuple(item.citation for item in authorization.contradictions))


class CultureGraph:
    """Candidate revision history. Materialize a new view for each access request."""

    def __init__(self, records: Iterable[Record]) -> None:
        self.records = tuple(sorted(records, key=_key))
        self.heads = _heads(self.records)
        self._by_key = {_key(record): record for record in self.records}

    def updated(self, records: Iterable[Record]) -> CultureGraph:
        combined = dict(self._by_key)
        for record in records:
            key = _key(record)
            if key in combined and combined[key] != record:
                raise ValueError("cultural_revision_reused")
            combined[key] = record
        return CultureGraph(combined.values())

    def claim(self, record: Record) -> ClaimRevision:
        if self._by_key.get(_key(record)) != record:
            raise ValueError("culture_claim_outside_graph")
        previous = self._by_key[record.record_type, record.id, record.previous] if record.previous else None
        return record.claim(supersedes=previous.claim().key.revision if previous else None)

    def pending_records(self) -> tuple[UnresolvedRecord, ...]:
        """Unreviewed topology diagnostics, kept in the local admission channel."""
        nodes = {record.id: record for record in self.heads if isinstance(record, Node)}
        unresolved = []
        for record in self.heads:
            missing = any(key not in nodes for key in _reference_targets(record))
            if missing or not _valid_types(record, nodes):
                unresolved.append(UnresolvedRecord(record.record_type, record.id,
                                                   "missing_endpoint" if missing else "wrong_endpoint_types"))
        return tuple(sorted(unresolved))

    def view(
        self, journal: DecisionJournal, scope: RightsScope, source_requests: Mapping[RevisionKey, RightsRequest],
    ) -> CultureView:
        # A question turn can be kept as a candidate. It never enters the view or its index.
        records = tuple(item for item in self.heads if not isinstance(item, InterviewTurn) or item.kind is TurnKind.ANSWER)
        claims = tuple(self.claim(record) for record in records)
        decisions = journal.authorized_claims(claims, scope, source_requests)
        node_proofs = {item.id: _proof(item, decision)
                       for item, decision in zip(records, decisions, strict=True)
                       if isinstance(item, Node) and decision.status == "supported"}
        nodes = {key: item.record for key, item in node_proofs.items()}
        relations: list[Proof[Relation]] = []
        reported_credits: list[Proof[Relation]] = []
        relation_conflicts: list[Proof[Relation]] = []
        turns: list[Proof[InterviewTurn]] = []
        archive: list[Proof[Preservation]] = []
        identities: list[Proof[Identity]] = []
        unresolved: list[QueueItem] = []
        for record, claim, decision in zip(records, claims, decisions, strict=True):
            if isinstance(record, Node) or any(key not in nodes for key in _reference_targets(record)):
                continue
            if not _valid_types(record, nodes):
                continue
            if decision.status != "supported":
                if decision.status in {"conflict", "contradicted"} and isinstance(record, Relation):
                    relation_conflicts.append(_proof(record, decision))
                continue
            if isinstance(record, Relation):
                if record.attribution is Attribution.REPORTED and record.predicate in CREDIT_PREDICATES:
                    reported_credits.append(_proof(record, decision))
                else:
                    relations.append(_proof(record, decision))
            elif isinstance(record, InterviewTurn):
                turns.append(_proof(record, decision))
            elif isinstance(record, Preservation):
                if record.match is not MatchState.CONFIRMED or _independent(claim, decision):
                    archive.append(_proof(record, decision))
            elif isinstance(record, Identity):
                if _identity_supported(record, claim, decision):
                    identities.append(_proof(record, decision))
                else:
                    unresolved.append(QueueItem(record.left, record.right, "independent_corroboration_required"))
        canonical_ids, blocked = _identity_groups(nodes, identities)
        splits = {(item.record.left, item.record.right) for item in identities if item.record.action is IdentityAction.SPLIT}
        unresolved.extend(QueueItem(left, right, "conflicting_identity_chain") for left, right in blocked)
        unresolved.extend(_alias_queue(nodes, canonical_ids, splits, unresolved))
        cited_disputes = [item for item in relation_conflicts if item.citations and item.record.attribution is not Attribution.REPORTED]
        conflicting_ids = _relation_conflicts(relations + cited_disputes, canonical_ids)
        for item in relations:
            if item.record.id in conflicting_ids:
                relation_conflicts.append(item)
        return CultureView(
            tuple(node_proofs.values()), tuple(item for item in relations if item.record.id not in conflicting_ids),
            tuple(reported_credits), tuple(sorted(relation_conflicts, key=lambda item: item.record.id)), tuple(identities),
            tuple(sorted(set(unresolved))), tuple(turns), tuple(archive), tuple(sorted(canonical_ids.items())), scope.use,
        )


def _identity_supported(record: Identity, claim: ClaimRevision, decision: AuthorizedClaim) -> bool:
    if record.basis is IdentityBasis.HUMAN_REVIEW:
        return any(has_scoped_authority(item.citation.authority, claim.scope) for item in decision.support)
    return _independent(claim, decision)


def _independent(claim: ClaimRevision, decision: AuthorizedClaim) -> bool:
    eligible = [item for item in decision.support if has_scoped_authority(item.citation.authority, claim.scope)]
    return any(
        lookup_key(a.publisher) != lookup_key(b.publisher) and a.citation.source.series != b.citation.source.series
        and a.citation.snapshot_sha256 != b.citation.snapshot_sha256
        for a, b in combinations(eligible, 2)
    )


def _identity_groups(
    nodes: Mapping[str, Node], decisions: list[Proof[Identity]],
) -> tuple[dict[str, str], set[tuple[str, str]]]:
    neighbours: dict[str, set[str]] = defaultdict(set)
    splits = set()
    for item in decisions:
        record = item.record
        if record.action is IdentityAction.SPLIT:
            splits.add((record.left, record.right))
        else:
            neighbours[record.left].add(record.right)
            neighbours[record.right].add(record.left)
    canonical_ids = {node: node for node in nodes}
    blocked: set[tuple[str, str]] = set()
    seen: set[str] = set()
    for start in sorted(neighbours):
        if start in seen:
            continue
        component = _reachable(start, neighbours)
        seen.update(component)
        if any(left in component and right in component for left, right in splits):
            blocked.update((a, b) for a in component for b in neighbours[a] if a < b)
        else:
            canonical_ids.update(dict.fromkeys(component, min(component)))
    return canonical_ids, blocked


def _reachable(start: str, neighbours: Mapping[str, set[str]]) -> set[str]:
    pending = [start]
    seen: set[str] = set()
    while pending:
        item = pending.pop()
        if item not in seen:
            seen.add(item)
            pending.extend(neighbours.get(item, set()) - seen)
    return seen


def _alias_queue(
    nodes: Mapping[str, Node], canonical_ids: Mapping[str, str], splits: set[tuple[str, str]],
    unresolved: list[QueueItem],
) -> Iterable[QueueItem]:
    names: dict[str, set[str]] = defaultdict(set)
    for node in nodes.values():
        if node.kind in ACTORS:
            for name in node.names:
                names[lookup_key(name.spelling)].add(node.id)
    already = {(item.left, item.right) for item in unresolved} | splits
    proposed = {pair for matches in names.values() for pair in combinations(sorted(matches), 2)}
    return (QueueItem(left, right, "shared_name_requires_review") for left, right in sorted(proposed - already)
            if canonical_ids[left] != canonical_ids[right])


def _relation_conflicts(relations: list[Proof[Relation]], identity: Mapping[str, str]) -> set[str]:
    exclusive: dict[tuple[str, Predicate, str], list[Relation]] = defaultdict(list)
    supersedes: dict[str, set[str]] = defaultdict(set)
    for proof in relations:
        item = proof.record
        if item.predicate is Predicate.SUPERSEDES:
            supersedes[item.subject].add(item.object)
        slot = item.exclusive_slot
        if item.predicate in {Predicate.EDITION_OF, Predicate.PART_OF}:
            slot = "single_parent"
        elif item.predicate is Predicate.HELD_AT and slot is None:
            slot = "venue"
        if slot is not None:
            exclusive[item.subject, item.predicate, slot].append(item)
    conflicts = {
        record.id for values in exclusive.values() for a, b in combinations(values, 2)
        if identity[a.object] != identity[b.object] and (a.during is None or b.during is None or a.during.overlaps(b.during))
        for record in (a, b)
    }
    for proof in relations:
        item = proof.record
        if item.predicate is Predicate.SUPERSEDES and item.subject in _reachable(item.object, supersedes):
            conflicts.add(item.id)
    return conflicts


@dataclass(frozen=True)
class CultureView:
    nodes: tuple[Proof[Node], ...]
    relations: tuple[Proof[Relation], ...]
    reported_credits: tuple[Proof[Relation], ...]
    conflicts: tuple[Proof[Relation], ...]
    identity_decisions: tuple[Proof[Identity], ...]
    unresolved_identities: tuple[QueueItem, ...]
    turns: tuple[Proof[InterviewTurn], ...]
    preservation: tuple[Proof[Preservation], ...]
    canonical_ids: tuple[tuple[str, str], ...]
    use: Use

    def lookup(self, spelling: str, *, on: date | None = None, kind: NodeKind | None = None) -> tuple[Proof[Node], ...]:
        normalized = lookup_key(spelling)
        return tuple(item for item in self.nodes if (kind is None or item.record.kind is kind) and any(
            lookup_key(name.spelling) == normalized and (on is None or name.during is None or name.during.contains(on))
            for name in item.record.names
        ))

    def edges(self, subject: str, predicate: Predicate | None = None) -> tuple[Proof[Relation], ...]:
        return tuple(item for item in self.relations if item.record.subject == subject
                     and (predicate is None or item.record.predicate is predicate))

    def edition(self, edition_id: str) -> EditionReport | None:
        nodes = {item.record.id: item for item in self.nodes}
        edition = nodes.get(edition_id)
        if edition is None or edition.record.kind is not NodeKind.EDITION:
            return None
        appearances = []
        for link in self.relations:
            item = link.record
            if item.predicate is Predicate.PART_OF and item.object == edition_id and nodes[item.subject].record.kind in OCCURRENCES:
                credits = tuple(edge for edge in self.edges(item.subject) if edge.record.predicate in PERFORMANCE_CREDITS)
                reports = tuple(edge for edge in self.reported_credits if edge.record.subject == item.subject)
                appearances.append(EventAppearance(nodes[item.subject], link, self.edges(item.subject, Predicate.HELD_AT), credits, reports))
        targets = {edition_id, *(item.occurrence.record.id for item in appearances)}
        reporting = tuple(Coverage(nodes[item.record.subject], item, self.edges(item.record.subject, Predicate.AUTHORED_BY))
                          for item in self.relations if item.record.predicate is Predicate.FEATURES and item.record.object in targets)
        festival = self.edges(edition_id, Predicate.EDITION_OF)
        venues = self.edges(edition_id, Predicate.HELD_AT)
        shown = targets | {item.record.object for item in (*festival, *venues)}
        for appearance in appearances:
            shown.update(item.record.object for item in (*appearance.credits, *appearance.reported_credits, *appearance.venues))
        shown.update(item.story.record.id for item in reporting)
        shown.update(author.record.object for item in reporting for author in item.authors)
        conflicts = tuple(item for item in self.conflicts if item.record.subject in targets
                          or item.record.predicate is Predicate.PART_OF and item.record.object == edition_id)
        shown.update(key for item in conflicts for key in (item.record.subject, item.record.object))
        return EditionReport(edition, festival, venues, tuple(appearances), reporting, conflicts,
                             tuple(nodes[key] for key in sorted(shown)))

    def interview_answers(self, interview_id: str) -> tuple[Proof[InterviewTurn], ...]:
        return tuple(sorted((item for item in self.turns if item.record.interview == interview_id),
                            key=lambda item: (item.record.position, item.record.id)))

    def related_publications(self, publication: str, *, adjacent_urls: Iterable[str] = ()) -> tuple[Proof[Relation], ...]:
        urls = {item.record.id: item.record.canonical_url for item in self.nodes}
        excluded = {_url_key(url) for url in adjacent_urls}
        current = urls.get(publication)
        if current:
            excluded.add(_url_key(current))
        links = []
        for edge in self.edges(publication, Predicate.LINKS_TO):
            url = urls.get(edge.record.object)
            if url and (key := _url_key(url)) not in excluded:
                excluded.add(key)
                links.append(edge)
        return tuple(links)

    def missing_sources(self) -> tuple[Proof[Preservation], ...]:
        return tuple(item for item in self.preservation if item.record.status is not AssetStatus.AVAILABLE)

    def preservation_counts(self) -> dict[str, int]:
        return {state.value: sum(item.record.match is state for item in self.preservation) for state in MatchState}

    def archive_leads(self, record_id: str) -> tuple[ArchiveLead, ...]:
        source = next((item.record for item in self.preservation if item.record.id == record_id), None)
        if source is None:
            return ()
        leads = []
        for item in self.preservation:
            target = item.record
            if target.id == record_id:
                continue
            same_url = bool(source.original_url and target.original_url
                            and _url_key(source.original_url) == _url_key(target.original_url))
            same_credit = bool(source.observed_credit and target.observed_credit
                               and lookup_key(source.observed_credit) == lookup_key(target.observed_credit))
            same_period = bool(source.historical_dates and target.historical_dates
                               and source.historical_dates.overlaps(target.historical_dates))
            if same_url or (same_credit and same_period):
                reasons = tuple(label for value, label in ((same_url, "original_url"), (same_credit, "observed_credit"),
                                                           (same_period, "overlapping_historical_dates")) if value)
                leads.append(ArchiveLead(item, reasons))
        return tuple(leads)


def _url_key(value: str) -> str:
    parsed = urlsplit(value)
    scheme, host = parsed.scheme.lower(), parsed.netloc.lower()
    if scheme == "https" and parsed.port == 443 or scheme == "http" and parsed.port == 80:
        host = host.rsplit(":", 1)[0]
    return urlunsplit((scheme, host, parsed.path.rstrip("/") or "/", parsed.query, ""))
