"""Append-only private editorial review and correction workflows."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime
import difflib
from enum import StrEnum
from types import MappingProxyType

from ._journal_store import Entry
from .article_gate import Gate, HoldCode, PassageCheck, ReviewAccess, check_package
from .article_io import _draft
from .article_types import (
    LANE_ROLE, RECIPES, DraftPackage, Lane, Operator, Passage, Pitch, Role, Stage, Vote, Workflow, digest, required_lanes,
)
from .culture_types import canonical, identifier
from .decision_journal import DecisionJournal
from .evidence import stable_id
from .lineage import text


class EditKind(StrEnum):
    CORRECTION = "correction"
    ROLLBACK = "rollback"


@dataclass(frozen=True)
class Correction:
    id: str
    kind: EditKind
    reason: str
    prior_digest: str
    proposed_digest: str
    passages: tuple[str, ...]
    metadata: tuple[str, ...]
    proposer: str
    proposed_at: datetime
    restores: str | None
    outcome: Vote | None = None
    reviewer: str | None = None
    reviewed_at: datetime | None = None
    review_reason: str | None = None


@dataclass(frozen=True)
class PassageDiff:
    passage: str
    lines: tuple[str, ...]
    display_withheld: bool


@dataclass(frozen=True)
class PassageReview:
    passage: str
    lane: Lane
    vote: Vote
    reviewer: str
    reason: str
    current: bool


@dataclass(frozen=True)
class ReviewState:
    article: str
    workflow: Workflow
    stage: Stage
    revision: str | None = None
    revision_digest: str | None = None
    checks: tuple[PassageCheck, ...] = ()
    passage_reviews: tuple[PassageReview, ...] = ()
    pending_reviews: tuple[tuple[str, Lane], ...] = ()
    unresolved: tuple[str, ...] = ()
    byline: str | None = None
    metadata_hold: HoldCode | None = None


_PACKAGE_METADATA = ("title", "locale", "outline", "seo", "disclosures", "unresolved")


def _changed_passages(before: DraftPackage, after: DraftPackage) -> tuple[str, ...]:
    old, new = ({row.id: row for row in package.passages} for package in (before, after))
    annotations_before, annotations_after = ({row.id: row for row in package.annotations} for package in (before, after))
    changed = {key for key in old.keys() | new.keys() if old.get(key) != new.get(key)}
    changed.update(
        item.id for item in after.passages if any(
            annotations_before.get(key) != annotations_after.get(key) for key in item.annotations
        )
    )
    return tuple(sorted(changed))


class ArticleDesk:
    """Trusted local interface over the same store as evidence and rights."""

    def __init__(self, journal: DecisionJournal, operators: Mapping[str, Operator]) -> None:
        self._journal = journal
        self._store = journal._store
        for actor, operator in operators.items():
            identifier(actor)
            if type(operator) is not Operator:
                raise ValueError("invalid_article_operator")
        self._operators = MappingProxyType(dict(operators))

    def _require(self, actor: str, *roles: Role) -> Operator:
        operator = self._operators.get(actor)
        if operator is None or roles and not operator.roles.intersection(roles):
            raise PermissionError("authorized_local_editorial_operator_required")
        return operator

    def _pitch(self, article: str) -> Pitch:
        identifier(article)
        event = self._store.get("article_pitch", article)
        if event is None:
            raise ValueError("article_pitch_missing")
        fields = event.data["pitch"]
        return Pitch(**{**fields, "workflow": Workflow(fields["workflow"])})

    def _get(self, article: str, revision_digest: str | None = None) -> DraftPackage:
        if revision_digest is not None:
            digest(revision_digest)
        event = (self._store.latest("article_revision", article) if revision_digest is None else
                 self._store.get("article_revision", revision_digest))
        if event is None or event.subject != article:
            raise ValueError("article_revision_missing")
        return self._package(event)

    @staticmethod
    def _package(entry: Entry) -> DraftPackage:
        return _draft(**entry.data["package"])

    def _current(self, article: str, expected: str) -> DraftPackage:
        digest(expected)
        package = self._get(article)
        if package.digest != expected:
            raise ValueError("article_revision_no_longer_current")
        return package

    def _append_package(self, package: DraftPackage, actor: str, now: datetime) -> None:
        if any(event.data["package"]["revision"] == package.revision for event in self._store.entries("article_revision", package.article)):
            raise ValueError("article_revision_reused")
        self._store.append("article_revision", package.digest, package.article, actor, now, {"package": asdict(package)})

    def open_pitch(self, pitch: Pitch, *, actor: str) -> None:
        self._require(actor, Role.AUTHOR, Role.EDITOR)
        with self._store.transaction(self._journal._clock()) as now:
            self._store.append("article_pitch", pitch.article, pitch.article, actor, now, {"pitch": asdict(pitch)})

    def begin_research(self, article: str, note: str, *, actor: str) -> None:
        self._require(actor, Role.RESEARCHER, Role.EDITOR)
        text(note, limit=512)
        with self._store.transaction(self._journal._clock()) as now:
            self._pitch(article)
            self._store.append("article_research", article, article, actor, now, {"note": note})

    def submit_draft(self, package: DraftPackage, *, actor: str) -> str:
        self._require(actor, Role.AUTHOR, Role.EDITOR)
        with self._store.transaction(self._journal._clock()) as now:
            pitch = self._pitch(package.article)
            head = self._store.latest("article_revision", package.article)
            if head is not None and head.key == package.digest:
                return head.key
            if (self._store.get("article_research", package.article) is None or head is not None
                    or package.previous is not None or pitch.workflow is not package.workflow):
                raise ValueError("article_initial_draft_requires_research")
            self._append_package(package, actor, now)
            return package.digest

    def begin_review(self, article: str, expected: str, *, actor: str) -> None:
        self._require(actor, Role.AUTHOR, Role.EDITOR)
        with self._store.transaction(self._journal._clock()) as now:
            package = self._current(article, expected)
            if self._store.get("article_review_started", package.digest) is None:
                self._store.append("article_review_started", package.digest, article, actor, now, {})

    def confirm_byline(self, article: str, expected: str, *, actor: str) -> None:
        operator = self._require(actor, Role.AUTHOR)
        assert operator.display_name is not None
        with self._store.transaction(self._journal._clock()) as now:
            package = self._current(article, expected)
            previous = self._store.latest("article_byline", article)
            if previous is not None and previous.actor != actor:
                raise PermissionError("article_byline_belongs_to_another_author")
            self._store.append("article_byline", package.digest, article, actor, now, {"name": operator.display_name})

    def resolve_decision(self, article: str, expected: str, decision: str, reason: str, *, actor: str) -> None:
        self._require(actor, Role.EDITOR)
        identifier(decision)
        text(reason, limit=768)
        with self._store.transaction(self._journal._clock()) as now:
            package = self._current(article, expected)
            if decision not in {row.id for row in package.unresolved}:
                raise ValueError("article_editorial_decision_unknown")
            key = stable_id("article-open-decision-v1", expected, decision)
            self._store.append("article_resolution", key, article, actor, now,
                               {"revision": expected, "decision": decision, "reason": reason})

    def record_review(
        self, article: str, expected: str, passage: str, lane: Lane, vote: Vote, reason: str, access: ReviewAccess, *,
        review_id: str, actor: str,
    ) -> None:
        identifier(review_id)
        identifier(passage)
        text(reason, limit=768)
        if type(lane) is not Lane or type(vote) is not Vote:
            raise ValueError("invalid_article_review")
        with self._store.transaction(self._journal._clock()) as now:
            package = self._current(article, expected)
            self._require(actor, self._lane_role(package, lane))
            row = next((item for item in package.passages if item.id == passage), None)
            if (row is None or lane not in required_lanes(row)
                    or self._store.get("article_review_started", expected) is None):
                raise ValueError("article_passage_review_unavailable")
            if access.scope.article_ref != article:
                raise PermissionError("article_scope_mismatch")
            basis = None
            if vote is Vote.ACCEPT:
                gate = check_package(package, access, self._journal, now)
                if next(result for result in gate.passages if result.passage == passage).holds:
                    raise ValueError("article_passage_evidence_or_rights_blocked")
                basis = gate.evidence_digest
            key = stable_id("article-passage-review-v1", article, review_id)
            self._store.append("article_passage_review", key, expected, actor, now, {
                "passage": passage, "lane": lane, "vote": vote, "reason": reason, "basis": basis,
            })

    @staticmethod
    def _lane_role(package: DraftPackage, lane: Lane) -> Role:
        return RECIPES[package.workflow].specialist if lane is Lane.SPECIALIST else LANE_ROLE[lane]

    def _valid_byline(self, package: DraftPackage) -> str | None:
        card = self._store.get("article_byline", package.digest)
        principal = self._operators.get(card.actor) if card else None
        if card is not None and principal is not None and Role.AUTHOR in principal.roles and principal.display_name == card.data["name"]:
            return principal.display_name
        return None

    def _reviews(self, package: DraftPackage, gate: Gate) -> tuple[tuple[PassageReview, ...], tuple[str, ...]]:
        latest = {(event.data["passage"], Lane(event.data["lane"])): event
                  for event in self._store.entries("article_passage_review", package.digest)}
        results, accepted = [], []
        for (passage, lane), event in sorted(latest.items()):
            item = event.data
            current = (principal := self._operators.get(event.actor)) is not None and self._lane_role(package, lane) in principal.roles
            vote = Vote(item["vote"])
            if vote is Vote.ACCEPT:
                current = current and item["basis"] == gate.evidence_digest
                if current:
                    accepted.append(event.key)
            results.append(PassageReview(passage, lane, vote, event.actor, item["reason"], current))
        return tuple(results), tuple(accepted)

    def _signature(self, state: ReviewState, gate: Gate, review_ids: tuple[str, ...]) -> str:
        return stable_id("article-approval-basis-v1", state.revision_digest or "", gate.evidence_digest,
                         canonical(review_ids), state.byline or "")

    def _status(self, package: DraftPackage, gate: Gate, *, historical: bool = False) -> tuple[ReviewState, tuple[str, ...]]:
        key, article = package.digest, package.article
        approvals = self._store.entries("article_approval", article)
        byline = self._valid_byline(package)
        reviews, accepted = self._reviews(package, gate)
        passed = {(row.passage, row.lane) for row in reviews if row.current and row.vote is Vote.ACCEPT}
        pending = tuple((row.id, lane) for row in package.passages for lane in required_lanes(row) if (row.id, lane) not in passed)
        done = {event.data["decision"] for event in self._store.entries("article_resolution", article)
                if event.data["revision"] == key and (principal := self._operators.get(event.actor)) is not None
                and Role.EDITOR in principal.roles}
        unresolved = tuple(item.id for item in package.unresolved if item.id not in done)
        blocked = gate.metadata_hold is not None or any(row.holds for row in gate.passages)
        rejected = any(row.current and row.vote is Vote.REJECT for row in reviews)
        started = self._store.get("article_review_started", key) is not None
        active_approval = approvals[-1] if approvals else None
        state = ReviewState(article, package.workflow, Stage.IN_REVIEW, package.revision, key, gate.passages,
                            reviews, pending, unresolved, byline, gate.metadata_hold)
        if historical:
            stage = Stage.HISTORICAL
        elif active_approval is not None and active_approval.data["revision"] == key and (
            (principal := self._operators.get(active_approval.actor)) is not None and Role.EDITOR in principal.roles
            and not (blocked or pending or unresolved or rejected) and byline
            and active_approval.data["signature"] == self._signature(state, gate, accepted)
        ):
            stage = Stage.APPROVED
        elif active_approval is not None and (active_approval.data["revision"] == key or not started):
            stage = Stage.INVALIDATED
        elif not started:
            stage = Stage.DRAFT
        elif rejected:
            stage = Stage.CHANGES_REQUESTED
        elif blocked:
            stage = Stage.BLOCKED
        else:
            stage = Stage.IN_REVIEW
        return replace(state, stage=stage), accepted

    def status(self, article: str, access: ReviewAccess, *, actor: str) -> ReviewState:
        self._require(actor)
        if access.scope.article_ref != article:
            raise PermissionError("article_scope_mismatch")
        with self._store.transaction(self._journal._clock()) as now:
            pitch = self._pitch(article)
            if self._store.latest("article_revision", article) is None:
                research = self._store.get("article_research", article) is not None
                return ReviewState(article, pitch.workflow, Stage.RESEARCH if research else Stage.PITCH)
            package = self._get(article)
            gate = check_package(package, access, self._journal, now)
            return self._status(package, gate)[0]

    def approve(self, article: str, expected: str, access: ReviewAccess, *, approval_id: str, actor: str) -> ReviewState:
        self._require(actor, Role.EDITOR)
        identifier(approval_id)
        with self._store.transaction(self._journal._clock()) as now:
            package = self._current(article, expected)
            gate = check_package(package, access, self._journal, now)
            state, accepted = self._status(package, gate)
            if (self._store.get("article_review_started", expected) is None or state.pending_reviews or state.unresolved
                    or state.metadata_hold or any(row.holds for row in state.checks) or not state.byline):
                raise ValueError("article_approval_requires_all_current_reviews")
            key = stable_id("article-editor-approval-v1", article, approval_id)
            self._store.append("article_approval", key, article, actor, now,
                               {"revision": expected, "signature": self._signature(state, gate, accepted)})
            return self._status(package, gate)[0]

    @staticmethod
    def _edit_key(article: str, edit: str) -> str:
        identifier(edit)
        return stable_id("article-edit-v1", article, edit)

    def _propose(
        self, before: DraftPackage, after: DraftPackage, id: str, reason: str,
        kind: EditKind, restored: str | None, actor: str, now: datetime,
    ) -> Correction:
        key = self._edit_key(before.article, id)
        if (after.article, after.workflow, after.previous) != (before.article, before.workflow, before.digest):
            raise ValueError("article_correction_requires_current_base")
        if after.revision == before.revision or any(event.data["package"]["revision"] == after.revision
                                                   for event in self._store.entries("article_revision", after.article)):
            raise ValueError("article_revision_reused")
        self._store.append("article_edit", key, before.article, actor, now, {
            "id": id, "kind": kind, "reason": reason, "base": before.digest, "proposed": after.digest,
            "restores": restored, "passages": _changed_passages(before, after),
            "metadata": tuple(key for key in _PACKAGE_METADATA if getattr(before, key) != getattr(after, key)),
            "replacement": asdict(after),
        })
        event = self._store.get("article_edit", key)
        assert event is not None
        return self._correction(event)

    def propose_correction(self, after: DraftPackage, *, edit_id: str, reason: str, actor: str) -> Correction:
        self._require(actor, Role.AUTHOR, Role.EDITOR, Role.RESEARCHER, Role.COPY_EDITOR)
        text(reason, limit=768)
        with self._store.transaction(self._journal._clock()) as now:
            return self._propose(self._get(after.article), after, edit_id, reason, EditKind.CORRECTION, None, actor, now)

    def propose_rollback(
        self, article: str, previous: str, new_revision: str, *, edit_id: str, reason: str, actor: str,
    ) -> Correction:
        self._require(actor, Role.EDITOR)
        text(reason, limit=768)
        with self._store.transaction(self._journal._clock()) as now:
            current, old = self._get(article), self._get(article, previous)
            if old.digest == current.digest:
                raise ValueError("article_rollback_requires_historical_revision")
            return self._propose(current, replace(old, revision=new_revision, previous=current.digest),
                                 edit_id, reason, EditKind.ROLLBACK, old.digest, actor, now)

    def _edit(self, article: str, id: str) -> Entry:
        event = self._store.get("article_edit", self._edit_key(article, id))
        if event is None:
            raise ValueError("article_correction_unknown")
        return event

    def _correction(self, event: Entry) -> Correction:
        data = event.data
        decision = self._store.get("article_edit_decision", event.key)
        return Correction(data["id"], EditKind(data["kind"]), data["reason"], data["base"], data["proposed"],
                          tuple(data["passages"]), tuple(data["metadata"]), event.actor, datetime.fromisoformat(event.at), data["restores"],
                          Vote(decision.data["vote"]) if decision else None, decision.actor if decision else None,
                          datetime.fromisoformat(decision.at) if decision else None, decision.data["reason"] if decision else None)

    def decide_correction(self, article: str, edit_id: str, vote: Vote, reason: str, *, actor: str) -> Correction:
        self._require(actor, Role.EDITOR)
        if type(vote) is not Vote:
            raise ValueError("invalid_article_correction_vote")
        text(reason, limit=768)
        with self._store.transaction(self._journal._clock()) as now:
            event = self._edit(article, edit_id)
            previous = self._store.get("article_edit_decision", event.key)
            if vote is Vote.ACCEPT and previous is None:
                self._current(article, event.data["base"])
                self._append_package(_draft(**event.data["replacement"]), actor, now)
            self._store.append("article_edit_decision", event.key, article, actor, now, {"vote": vote, "reason": reason})
            return self._correction(event)

    def corrections(self, article: str, *, actor: str) -> tuple[Correction, ...]:
        self._require(actor)
        with self._store.transaction(self._journal._clock()):
            self._pitch(article)
            return tuple(self._correction(item) for item in self._store.entries("article_edit", article))

    def correction_diff(self, article: str, edit_id: str, access: ReviewAccess, *, actor: str) -> tuple[PassageDiff, ...]:
        self._require(actor)
        with self._store.transaction(self._journal._clock()) as now:
            event = self._edit(article, edit_id)
            before, after = self._get(article, event.data["base"]), _draft(**event.data["replacement"])
            left, right = ({row.id: row.candidate for row in item.passages} for item in (before, after))
            gates = tuple(check_package(item, access, self._journal, now) for item in (before, after))
            hidden = {row.passage for gate in gates for row in gate.passages if not row.text_visible}
            withhold_metadata = bool(hidden) or any(gate.metadata_hold for gate in gates)
            metadata = tuple(
                PassageDiff(f"article/{key}", (), True) if withhold_metadata else PassageDiff(
                    f"article/{key}", tuple(difflib.unified_diff(
                        canonical(asdict(before)[key]).splitlines(), canonical(asdict(after)[key]).splitlines(),
                        before.revision, after.revision, lineterm="",
                    )), False,
                ) for key in event.data["metadata"]
            )
            passages = tuple(
                PassageDiff(id, (), True) if id in hidden else PassageDiff(
                    id, tuple(difflib.unified_diff(left.get(id, "").splitlines(keepends=True),
                                                 right.get(id, "").splitlines(keepends=True),
                                                 before.revision, after.revision, lineterm="")), False,
                ) for id in event.data["passages"]
            )
            return (*metadata, *passages)

    def preview(self, article: str, access: ReviewAccess, *, actor: str, revision_digest: str | None = None) -> str:
        self._require(actor)
        with self._store.transaction(self._journal._clock()) as now:
            package = self._get(article, revision_digest)
            gate = check_package(package, access, self._journal, now)
            historical = package.digest != self._get(article).digest
            state, _ = self._status(package, gate, historical=historical)
            return _render(package, state)


def _render(package: DraftPackage, state: ReviewState) -> str:
    lines = ["PRIVATE EDITORIAL PREVIEW", f"{state.article}/{state.revision} · {state.stage.value}",
             f"Workflow · {state.workflow.value}", f"Review rubric · {RECIPES[state.workflow].rubric}"]
    if state.byline:
        lines.append(f"Confirmed human byline · {state.byline}")
    all_visible = state.metadata_hold is None and all(item.text_visible for item in state.checks)
    if state.metadata_hold:
        lines.append(f"Check · {state.metadata_hold.value}")
    if all_visible:
        lines.append(f"Candidate title · {package.title}")
    checks = {row.passage: row for row in state.checks}
    passages: dict[str, Passage] = {row.id: row for row in package.passages}
    for outline in package.outline:
        lines.extend(("", outline.heading if all_visible else outline.section.value))
        if all_visible:
            lines.append(outline.intent)
        for id in outline.passages:
            row, check = passages[id], checks[id]
            lines.append(f"[{id}] {row.candidate if check.text_visible else 'Candidate text withheld for review.'}")
            if check.text_visible and check.attribution:
                lines.append(f"Speaker · {check.attribution}")
            if check.original_quotation is not None:
                lines.append(f"Original quotation ({check.quotation_locale}) · {check.original_quotation}")
            if check.text_visible and row.translation and all_visible:
                note = row.translation
                lines.append(f"Translation · {note.original_locale} to {note.target_locale} · {note.translator}")
                lines.append(note.note)
            if check.text_visible and row.image and all_visible:
                lines.extend((f"Image credit · {row.image.credit}", f"Alternative text · {row.image.alt_text}", row.image.requirement))
            for citation in check.citations:
                lines.append(f"Source · {citation.reference} · {citation.source.revision} · {citation.locator.anchor}")
            if check.holds:
                lines.append("Check · " + ", ".join(item.value for item in check.holds))
    if all_visible:
        lines.extend(("", "SEO suggestions for review", package.seo.title, package.seo.description, ", ".join(package.seo.terms)))
        lines.extend(f"Disclosure · {item}" for item in package.disclosures)
    for decision in package.unresolved:
        if decision.id in state.unresolved:
            lines.append(f"Open decision · {decision.question if all_visible else decision.id}")
    lines.extend(f"Pending review · {id} · {lane.value}" for id, lane in state.pending_reviews)
    return "\n".join(lines) + "\n"
