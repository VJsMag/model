"""Append-only, independently reviewed feedback in the private decision journal."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime

from ._journal_store import Entry, encode
from .decision_journal import DecisionJournal, ReviewerRole, WorkstationEvidence
from .evidence import stable_id
from .feedback_types import Kind, Observation, Origin, Rule, Verdict, code, exact_query, words
from .lineage import ClaimKind, ClaimScope, SourceKind, text
from .rights import RightsScope, Use
from .workstation_files import digest_value

_VERSION = "feedback-v1"


@dataclass(frozen=True)
class Reviewed:
    rule: Rule
    current: bool


@dataclass(frozen=True)
class View:
    snapshot: str | None
    reviewed: tuple[Reviewed, ...]
    evidence: tuple[WorkstationEvidence, ...]


def _rule(event: Entry) -> Rule:
    row = event.data["rule"]
    return Rule(Kind(row["kind"]), row["trigger"], row["value"], row["version"])


class FeedbackMemory:
    """The host binds actor to its authenticated local operator, never to proposal input."""

    def __init__(self, journal: DecisionJournal, scope: RightsScope, actor: str) -> None:
        if scope.use is not Use.VIEW or scope.platform != "local-workstation":
            raise ValueError("feedback_requires_local_workstation_scope")
        text(actor, limit=128)
        self.journal = journal
        self.store = journal._store
        self.scope = stable_id(_VERSION, encode(asdict(scope)))
        self.scopes = (scope, replace(scope, use=Use.INDEX), replace(scope, use=Use.QUOTE))
        self.actor = actor

    def _reviewer(self) -> None:
        self.journal._require(self.actor, ReviewerRole.EVIDENCE)

    def _operator(self) -> None:
        if not any(self.journal._has_role(self.actor, role) for role in ReviewerRole):
            raise PermissionError("feedback_operator_required")

    def _entry(self, kind: str, key: str) -> Entry:
        event = self.store.get(kind, digest_value(key))
        if event is None or event.data.get("scope") != self.scope:
            raise ValueError("feedback_record_unavailable")
        return event

    def propose(self, rule: Rule, origin: Origin, *, issue: str | None = None) -> str:
        self._operator()
        if type(origin) is not Origin:
            raise ValueError("invalid_feedback_origin")
        if issue is not None:
            code(issue)
        data = {"scope": self.scope, "origin": origin, "rule": asdict(rule), "issue": issue}
        key = stable_id(_VERSION, self.actor, encode(data))
        with self.store.transaction(self.journal._clock()) as now:
            if issue is not None and not any(
                entry.data["pattern"] == issue for entry in self.store.entries("feedback_observation", self.scope)
            ):
                raise ValueError("feedback_issue_unknown")
            if self.store.get("feedback_proposal", key) is None and len(
                self.store.entries("feedback_proposal", self.scope)
            ) >= 2000:
                raise ValueError("feedback_proposal_capacity")
            self.store.append("feedback_proposal", key, self.scope, self.actor, now, data)
        return key

    def _backed(self, rule: Rule, records: dict[str, WorkstationEvidence]) -> bool:
        if rule.binding is None:
            return True
        item = records.get(rule.binding)
        if item is None or item.version != rule.version:
            return False
        source = self.store.get("source", item.citation.source.id)
        if source is None:
            return False
        source_version = source.data["record"].get("product_version")
        if source_version is not None and source_version != rule.version:
            return False
        if rule.kind is not Kind.PROCEDURE:
            return True
        claim = self.store.get("claim", item.claim.id)
        if claim is None:
            return False
        record = claim.data["record"]
        return (item.citation.authority is SourceKind.REPRODUCED_TEST and source_version == rule.version
                and record["kind"] == ClaimKind.FACT and record["scope"] == ClaimScope.TECHNICAL)

    def _records(self, ids: tuple[str, ...], now: datetime) -> tuple[WorkstationEvidence, ...]:
        if len(ids) > 5000 or len(set(ids)) != len(ids):
            raise ValueError("invalid_feedback_evidence_set")
        evidence = self.journal._workstation_records(ids, self.scopes, now)
        versions = {}
        for record in evidence:
            key = record.citation.source.id
            if key not in versions:
                source = self.store.get("source", key)
                assert source is not None
                versions[key] = source.data["record"].get("product_version")
        # A binding cannot put a versioned manual into a different or unversioned lane.
        return tuple(record for record in evidence if versions[record.citation.source.id] in (None, record.version))

    def review(self, proposal: str, verdict: Verdict, *, previous: str | None, reason: str) -> str:
        self._reviewer()
        text(reason, limit=512)
        if type(verdict) is not Verdict:
            raise ValueError("invalid_feedback_verdict")
        if previous is not None:
            digest_value(previous)
        data = {"scope": self.scope, "verdict": verdict, "previous": previous, "reason": reason}
        key = stable_id(_VERSION, proposal, self.actor, encode(data))
        with self.store.transaction(self.journal._clock()) as now:
            event = self._entry("feedback_proposal", proposal)
            if event.actor == self.actor:
                raise PermissionError("independent_feedback_reviewer_required")
            current = self.store.latest("feedback_review", proposal)
            if current is not None and key == current.key:
                return key
            if (current.key if current else None) != previous:
                raise ValueError("feedback_review_changed")
            if len(self.store.entries("feedback_review", proposal)) >= 64:
                raise ValueError("feedback_review_capacity")
            rule = _rule(event)
            if verdict is Verdict.ACCEPTED and rule.binding is not None:
                approved = {item.binding_id: item for item in self._records((rule.binding,), now)}
                if not self._backed(rule, approved):
                    raise PermissionError("feedback_requires_current_reviewed_evidence")
            self.store.append("feedback_review", key, proposal, self.actor, now, data)
        return key

    def _review_entries(self, snapshot: str | None) -> tuple[Entry, ...]:
        if snapshot is None:
            return ()
        return tuple(self._entry("feedback_review", key) for key in
                     self._entry("feedback_snapshot", snapshot).data["reviews"])

    def _current_review(self, event: Entry) -> bool:
        latest = self.store.latest("feedback_review", event.subject)
        return (latest is not None and latest.key == event.key and event.data["verdict"] == Verdict.ACCEPTED
                and self.journal._has_role(event.actor, ReviewerRole.EVIDENCE))

    def _resolved(self, entries: tuple[Entry, ...], records: dict[str, WorkstationEvidence]) -> tuple[Reviewed, ...]:
        rules = []
        for event in entries:
            rule = _rule(self._entry("feedback_proposal", event.subject))
            rules.append(Reviewed(rule, self._current_review(event) and self._backed(rule, records)))
        return tuple(rules)

    def _check_entries(self, entries: tuple[Entry, ...], now: datetime) -> None:
        bindings = tuple(sorted({binding for event in entries
                                if (binding := _rule(self._entry("feedback_proposal", event.subject)).binding)}))
        records = {record.binding_id: record for record in self._records(bindings, now)}
        rules = self._resolved(entries, records)
        if any(not entry.current for entry in rules):
            raise PermissionError("feedback_snapshot_has_outdated_rules")
        scoped: dict[tuple[Kind, str], list[Rule]] = defaultdict(list)
        for entry in rules:
            rule = entry.rule
            trigger = exact_query(rule.trigger) if rule.binding else words(rule.trigger)
            matches = scoped[(rule.kind, trigger)]
            if any(rule.version is None or existing.version in (None, rule.version) for existing in matches):
                raise ValueError("overlapping_feedback_rules")
            matches.append(rule)

    def _active(self) -> str | None:
        event = self.store.latest("feedback_activation", self.scope)
        return event.data["snapshot"] if event else None

    def snapshot(self, reviews: tuple[str, ...], *, parent: str | None) -> str:
        self._reviewer()
        if len(reviews) > 128 or len(set(reviews)) != len(reviews):
            raise ValueError("invalid_snapshot_review_set")
        ids = sorted(digest_value(value) for value in reviews)
        if parent is not None:
            digest_value(parent)
        data = {"scope": self.scope, "parent": parent, "reviews": ids}
        id = stable_id(_VERSION, encode(data))
        with self.store.transaction(self.journal._clock()) as now:
            if parent != self._active():
                raise ValueError("feedback_snapshot_changed")
            entries = tuple(self._entry("feedback_review", key) for key in ids)
            self._check_entries(entries, now)
            if self.store.get("feedback_snapshot", id) is None:
                self.store.append("feedback_snapshot", id, self.scope, self.actor, now, data)
        return id

    def activate(self, snapshot: str | None, *, previous: str | None, reason: str, rollback: bool = False) -> str:
        self._reviewer()
        text(reason, limit=512)
        if previous is not None:
            digest_value(previous)
        with self.store.transaction(self.journal._clock()) as now:
            if self._active() != previous or snapshot == previous:
                raise ValueError("feedback_snapshot_changed")
            target = self._entry("feedback_snapshot", snapshot) if snapshot is not None else None
            if rollback:
                ancestor = previous
                while ancestor is not None and ancestor != snapshot:
                    ancestor = self._entry("feedback_snapshot", ancestor).data["parent"]
                if ancestor != snapshot:
                    raise ValueError("rollback_target_is_not_ancestor")
            elif target is None or target.data["parent"] != previous:
                raise ValueError("activation_requires_current_parent")
            self._check_entries(self._review_entries(snapshot), now)
            last = self.store.latest("feedback_activation", self.scope)
            data = {"scope": self.scope, "snapshot": snapshot, "previous": previous, "reason": reason,
                    "rollback": rollback, "previous_activation": last.key if last else None}
            id = stable_id(_VERSION, self.actor, encode(data))
            self.store.append("feedback_activation", id, self.scope, self.actor, now, data)
        return id

    @contextmanager
    def views(self, ids: tuple[str, ...], snapshots: tuple[str | None, ...] | None = None) -> Iterator[tuple[View, ...]]:
        """Hold live rights and accepted decisions through use of the local context."""
        self._operator()
        with self.store.transaction(self.journal._clock()) as now:
            selected = (self._active(),) if snapshots is None else snapshots
            evidence = self._records(ids, now)
            if sum(len(item.passage.encode()) + len(item.statement.encode()) for item in evidence) > 16 * 1024**2:
                raise ValueError("feedback_collection_limit")
            by_id = {item.binding_id: item for item in evidence}
            yield tuple(View(snapshot, self._resolved(self._review_entries(snapshot), by_id), evidence)
                        for snapshot in selected)

    def current_view(self, ids: tuple[str, ...]) -> View:
        """Read a snapshot for local computation before rechecking it at presentation."""
        with self.views(ids) as (view,):
            return view

    def observe(self, observation: Observation) -> None:
        self._operator()
        data = {"scope": self.scope, **asdict(observation)}
        key = stable_id(_VERSION, self.scope, observation.event)
        with self.store.transaction(self.journal._clock()) as now:
            if self.store.get("feedback_observation", key) is None and len(
                self.store.entries("feedback_observation", self.scope)
            ) >= 5000:
                raise ValueError("feedback_observation_capacity")
            self.store.append("feedback_observation", key, self.scope, self.actor, now, data)

    @contextmanager
    def inspect(self, proposal: str) -> Iterator[dict]:
        self._reviewer()
        with self.store.transaction(self.journal._clock()) as now:
            event = self._entry("feedback_proposal", proposal)
            rule = _rule(event)
            review = self.store.latest("feedback_review", proposal)
            evidence = self._records((rule.binding,), now) if rule.binding else ()
            by_id = {item.binding_id: item for item in evidence}
            permitted = self._backed(rule, by_id)
            yield {"proposal": proposal, "author": event.actor, "origin": event.data["origin"], "rule": asdict(rule),
                   "review": review.key if review else None, "verdict": review.data["verdict"] if review else "pending",
                   "issue": event.data.get("issue"), "current_backing": permitted,
                   "evidence": asdict(evidence[0]) if evidence and permitted else None,
                   "history": [{"review": entry.key, "actor": entry.actor, "at": entry.at, **entry.data}
                               for entry in self.store.entries("feedback_review", proposal)]}

    def status(self, ids: tuple[str, ...]) -> dict:
        self._reviewer()
        with self.views(ids) as (view,):
            reviews = []
            for proposal in self.store.entries("feedback_proposal", self.scope):
                review = self.store.latest("feedback_review", proposal.key)
                reviews.append({"proposal": proposal.key, "review": review.key if review else None,
                                "verdict": review.data["verdict"] if review else "pending"})
            cases: dict[tuple[str, str], set[str]] = defaultdict(set)
            counts: Counter[tuple[str, str]] = Counter()
            for event in self.store.entries("feedback_observation", self.scope):
                key = event.data["kind"], event.data["pattern"]
                cases[key].add(event.data["case"])
                counts[key] += 1
            addressed = {self._entry("feedback_proposal", review.subject).data.get("issue")
                         for review, entry in zip(self._review_entries(view.snapshot), view.reviewed, strict=True)
                         if entry.current}
            issues = [{"kind": kind, "pattern": name, "reports": counts[(kind, name)],
                       "distinct_cases": len(found), "recurring": len(found) >= 2,
                       "status": "active_feedback_linked" if name in addressed else "open"}
                      for (kind, name), found in sorted(cases.items())]
            versions = [{"snapshot": event.key, "parent": event.data["parent"], "at": event.at}
                        for event in self.store.entries("feedback_snapshot", self.scope)]
            return {"snapshot": view.snapshot, "versions": versions, "reviews": reviews, "issues": issues,
                    "outdated_rules": sum(not entry.current for entry in view.reviewed)}
