"""Private editorial review and current-version eligibility for tutorials."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from enum import StrEnum

from .decision_journal import Citation, DecisionJournal
from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, RevisionKey, SourceKind, text
from .rights import RightsRequest, RightsScope, Use
from .software import identifier
from .tutorials import (
    Outcome, Rig, Sample, SourcePin, Tutorial, canonical, digest, rehearse, sample, unique,
)


class ResourceState(StrEnum):
    AVAILABLE = "available"
    OFFLINE = "offline"
    BROKEN = "broken"


@dataclass(frozen=True)
class ResourceObservation:
    key: RevisionKey
    snapshot_sha256: str
    state: ResourceState
    checked_on: date

    def __post_init__(self) -> None:
        digest(self.snapshot_sha256)
        if type(self.key) is not RevisionKey or type(self.state) is not ResourceState or type(self.checked_on) is not date:
            raise ValueError("invalid_resource_observation")


@dataclass(frozen=True)
class OperatorRun:
    """A trusted operator's test submission. An exact reviewed test record is still required."""

    id: str
    tutorial_sha256: str
    rig_sha256: str
    operator: str
    performed_on: date
    source: SourcePin
    observations: tuple[tuple[str, Sample], ...]

    def __post_init__(self) -> None:
        identifier(self.id)
        digest(self.tutorial_sha256)
        digest(self.rig_sha256)
        text(self.operator, limit=128)
        if type(self.performed_on) is not date or type(self.source) is not SourcePin or len(self.observations) > 128:
            raise ValueError("invalid_operator_run")
        unique(tuple(key for key, _ in self.observations))
        for key, value in self.observations:
            identifier(key)
            sample(value)
        object.__setattr__(self, "observations", tuple(sorted(self.observations)))

    def claim(self) -> ClaimRevision:
        fingerprint = stable_id("tutorial-operator-run-v1", canonical(asdict(self)))
        return ClaimRevision(RevisionKey("tutorial-run", self.id, fingerprint), f"Operator completion {self.id}",
                             ClaimKind.FACT, ClaimScope.TECHNICAL, limitations=fingerprint)


class Documentation(StrEnum):
    UNREVIEWED = "documentation_unconfirmed"
    DOCUMENTED = "documented"


class Execution(StrEnum):
    NOT_EXECUTED = "NOT EXECUTED"
    OPERATOR_PASSED = "operator_passed"
    OPERATOR_FAILED = "operator_failed"


class Eligibility(StrEnum):
    CURRENT = "current_for_exact_rig"
    REHEARSAL_ONLY = "rehearsal_only"
    HISTORICAL = "historical"
    REVIEW_REQUIRED = "review_required"


@dataclass(frozen=True)
class TutorialReview:
    id: str
    revision: str
    eligibility: Eligibility
    documentation: Documentation
    execution: Execution
    reasons: tuple[str, ...]
    tutorial: Tutorial | None = None
    references: tuple[Citation, ...] = ()
    operator_run: OperatorRun | None = None
    operator_references: tuple[Citation, ...] = ()
    synthetic: bool = False


@dataclass(frozen=True)
class EditorialContext:
    """Supplied by the authenticated local host for this request."""

    journal: DecisionJournal
    scope: RightsScope
    source_requests: Mapping[RevisionKey, RightsRequest]
    rig: Rig | None
    resources: Mapping[str, ResourceObservation]
    on: date
    operators: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if (self.scope.use is not Use.VIEW or self.scope.platform != "private-editorial"
                or self.scope.purpose != "tutorial-review" or type(self.on) is not date):
            raise ValueError("private_tutorial_view_required")


class TutorialLibrary:
    def __init__(self, tutorials: Iterable[Tutorial]) -> None:
        groups: dict[str, list[Tutorial]] = defaultdict(list)
        for tutorial in tutorials:
            groups[tutorial.id].append(tutorial)
        self._records: dict[tuple[str, str], Tutorial] = {}
        self._heads = {}
        for id, versions in groups.items():
            revisions = {item.revision: item for item in versions}
            following = {item.previous: item for item in versions}
            if len(revisions) != len(versions) or len(following) != len(versions) or None not in following:
                raise ValueError("invalid_tutorial_revision_chain")
            active = following[None]
            seen = set()
            while active.revision not in seen:
                seen.add(active.revision)
                if active.revision not in following:
                    break
                active = following[active.revision]
            if len(seen) != len(versions):
                raise ValueError("invalid_tutorial_revision_chain")
            self._heads[id] = active.revision
            self._records.update({(id, item.revision): item for item in versions})

    def claim(self, tutorial: Tutorial) -> ClaimRevision:
        if self._records.get((tutorial.id, tutorial.revision)) != tutorial:
            raise ValueError("tutorial_not_in_library")
        return tutorial.claim()

    def revisions_for(self, id: str, rig: Rig) -> tuple[str, ...]:
        """List explicitly retrievable tutorial revisions for this exact historical setup."""
        items = (item for (key, _), item in self._records.items() if key == id and item.rig == rig)
        return tuple(item.revision for item in sorted(items, key=lambda item: (item.written_on, item.revision)))

    def review(
        self, id: str, revision: str, context: EditorialContext, *, runs: Iterable[OperatorRun] = (),
    ) -> TutorialReview:
        tutorial = self._records[id, revision]
        reasons: list[str] = []
        historical = self._heads[id] != revision
        if historical:
            reasons.append("tutorial_superseded")
        if context.rig is None:
            reasons.append("rig_inventory_missing")
        else:
            if tutorial.rig.software != context.rig.software:
                reasons.append("software_release_or_environment_changed")
                historical = True
            if tutorial.rig.hardware != context.rig.hardware:
                reasons.append("hardware_revision_or_firmware_changed")
                historical = True
        verified = tutorial.verified_on
        if verified is None or verified > context.on:
            reasons.append("documentation_verification_missing")
        elif context.on >= verified + timedelta(days=tutorial.review_window):
            reasons.append("documentation_review_expired")
        reasons.extend(_resource_findings(tutorial, context))
        candidates = tuple(
            run for run in runs
            if type(run) is OperatorRun and run.tutorial_sha256 == tutorial.fingerprint
            and run.rig_sha256 == tutorial.rig.fingerprint and run.operator in context.operators
            and run.operator != tutorial.verifier and verified is not None and verified <= run.performed_on <= context.on
        )
        unique(tuple(run.id for run in candidates))
        claims = (self.claim(tutorial), *(run.claim() for run in candidates))
        documents, *evidence = context.journal.supported_claim_citations(claims, context.scope, context.source_requests)
        documented = bool(verified and verified <= context.on and _exact_pins(tutorial.sources, documents))
        if not documented:
            reasons.append("documentation_evidence_unavailable")
        tested = _latest_run(tutorial, candidates, evidence) if documented else None
        execution = Execution.NOT_EXECUTED
        run = None
        run_citations: tuple[Citation, ...] = ()
        if tested:
            run, trace, run_citations = tested
            execution = Execution.OPERATOR_PASSED if trace is Outcome.COMPLETE else Execution.OPERATOR_FAILED
            if execution is Execution.OPERATOR_FAILED:
                reasons.append("operator_test_failed")
            if context.on >= run.performed_on + timedelta(days=tutorial.review_window):
                reasons.append("operator_retest_due")
        if historical:
            eligibility = Eligibility.HISTORICAL
        elif reasons:
            eligibility = Eligibility.REVIEW_REQUIRED
        elif execution is Execution.OPERATOR_PASSED:
            eligibility = Eligibility.CURRENT
        else:
            eligibility = Eligibility.REHEARSAL_ONLY
        return TutorialReview(
            id, revision, eligibility, Documentation.DOCUMENTED if documented else Documentation.UNREVIEWED,
            execution, tuple(dict.fromkeys(reasons)), tutorial if documented else None,
            documents if documented else (), run, run_citations,
        )

    def current(
        self, id: str, context: EditorialContext, *, runs: Iterable[OperatorRun] = (),
    ) -> TutorialReview | None:
        head = self._heads.get(id)
        if head is None:
            return None
        review = self.review(id, head, context, runs=runs)
        return review if review.eligibility is Eligibility.CURRENT else None


def _resource_findings(tutorial: Tutorial, context: EditorialContext) -> tuple[str, ...]:
    reasons = []
    for pin in tutorial.sources:
        observed = context.resources.get(pin.key.series)
        if observed is None or observed.checked_on > context.on:
            reasons.append("source_status_unknown")
        elif observed.key != pin.key or observed.snapshot_sha256 != pin.snapshot_sha256:
            reasons.append("source_revision_changed")
        elif observed.state is not ResourceState.AVAILABLE:
            reasons.append(f"resource_{observed.state}")
        elif context.on >= observed.checked_on + timedelta(days=tutorial.review_window):
            reasons.append("source_check_expired")
    return tuple(reasons)


def _exact_pins(pins: tuple[SourcePin, ...], citations: tuple[Citation, ...]) -> bool:
    return set(pins) == {SourcePin(item.source, item.snapshot_sha256, item.locator) for item in citations}


def _latest_run(
    tutorial: Tutorial, runs: tuple[OperatorRun, ...], evidence: list[tuple[Citation, ...]],
) -> tuple[OperatorRun, Outcome, tuple[Citation, ...]] | None:
    entries = [
        (run, rehearse(tutorial, dict(run.observations)).outcome, citations)
        for run, citations in zip(runs, evidence, strict=True)
        if _exact_pins((run.source,), citations)
        and all(item.authority is SourceKind.REPRODUCED_TEST for item in citations)
    ]
    # A same-day failure remains visible even if another run also passed.
    return max(entries, key=lambda row: (row[0].performed_on, row[1] is not Outcome.COMPLETE, row[0].id), default=None)


def render_private(review: TutorialReview) -> str:
    """Plain-text review packet. Source passages and operator observation values stay local to their records."""
    lines = ["PRIVATE EDITORIAL REVIEW", f"Tutorial {review.id} / {review.revision}",
             f"Eligibility: {review.eligibility}", f"Documentation: {review.documentation}",
             f"Test status: {review.execution}"]
    if review.synthetic:
        lines.append("SYNTHETIC REHEARSAL EXAMPLE — SIMULATION ONLY")
    if review.reasons:
        lines.append("Review findings: " + ", ".join(review.reasons))
    if review.operator_run:
        lines.append(f"Recorded operator test: {review.operator_run.performed_on} / {review.operator_run.operator}")
    tutorial = review.tutorial
    if tutorial is None:
        lines.append("Procedure unavailable for this review scope.")
        return "\n".join(lines) + "\n"
    lines.extend(["", tutorial.title, f"Audience: {tutorial.audience} / {tutorial.level}",
                  f"Written: {tutorial.written_on} / documentation verified: {tutorial.verified_on or 'unconfirmed'}",
                  f"Verifier: {tutorial.verifier or 'unconfirmed'}", f"Review window: {int(tutorial.review_window)} days",
                  "", "Exact rig"])
    for item in tutorial.rig.software:
        release, env = item.release, item.environment
        host = f", host {env.host} {env.host_version}" if env.host else ""
        qualifiers = f", qualifiers {', '.join(env.hardware)}" if env.hardware else ""
        lines.append(f"  {item.slot}: {release.product} / {release.edition} / {release.version}; "
                     f"{env.os} {env.os_version}, {env.architecture}, {env.deployment}{host}{qualifiers}")
    for hardware in tutorial.rig.hardware:
        lines.append(f"  {hardware.slot}: {hardware.manufacturer} {hardware.model} / {hardware.revision}; firmware {hardware.firmware}")
    lines.extend(["", "Signal diagram"])
    for leg in tutorial.signal_path:
        lines.append(f"  {leg.source} -> {leg.sink} [{leg.protocol} / {leg.essence}]")
    lines.extend(["", "Prerequisites"])
    for requirement in tutorial.prerequisites:
        lines.append(f"  {requirement.description} — observe {requirement.check.observation}")
    lines.extend(["", "Setup and expected observations"])
    for step in tutorial.steps:
        lines.append(f"  {step.id}: {step.instruction} — observe {step.check.observation} "
                     f"({step.check.comparison}: {step.check.expected}). On failure: {step.on_failure}.")
    lines.extend(["", "Diagnostic branches"])
    for branch in tutorial.branches:
        lines.append(f"  {branch.id}: {branch.symptom} — check {branch.check.observation} "
                     f"({branch.check.comparison}: {branch.check.expected}). Match: {branch.on_match}. "
                     f"Mismatch: {branch.on_mismatch}. Unavailable: {tutorial.default_recovery}.")
    lines.extend(["", "Recovery"])
    for action in tutorial.recovery:
        lines.append(f"  {action.id} [{action.action}]: {action.procedure} — confirm {action.check.observation} "
                     f"({action.check.comparison}: {action.check.expected}).")
    lines.extend(["", "Reviewed source references"])
    for citation in (*review.references, *review.operator_references):
        where = citation.locator
        lines.append(f"  {citation.reference} @ {citation.source.revision} / {where.kind} {where.anchor} "
                     f"[{where.start}–{where.end}]" + (f" page {where.page}" if where.page is not None else ""))
    if not review.references and review.synthetic:
        lines.extend(f"  Synthetic source lead: {pin.key.identifier} @ {pin.key.revision} / {pin.locator.anchor}" for pin in tutorial.sources)
    return "\n".join(lines) + "\n"
