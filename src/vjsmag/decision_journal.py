"""Durable local evidence, rights and downstream dependency decisions."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any

from ._journal_store import Entry, Store, encode
from .evidence import stable_id
from .lineage import (
    ClaimKind, ClaimRevision, ClaimScope, EvidenceDecision, EvidenceRecord, Finding,
    Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
    authority_rank, has_scoped_authority, text,
)
from .multimodal_types import MEDIA_KINDS, Modality, Observation, observation
from .rights import (
    Consent, MediaKind, MediaRevision, RightsDecision, RightsFinding, RightsGrant,
    RightsRequest, RightsScope, Use,
)


class ReviewerRole(StrEnum):
    EVIDENCE = "evidence"
    RIGHTS = "rights"


class ArtifactKind(StrEnum):
    DRAFT = "draft"
    TUTORIAL = "tutorial"
    QUOTE = "quote"
    SUGGESTION = "suggestion"
    TRANSCRIPT = "transcript"
    INDEX = "index"


ARTIFACT_RIGHTS = {
    ArtifactKind.QUOTE: frozenset({Use.QUOTE}),
    ArtifactKind.TRANSCRIPT: frozenset({Use.TRANSCRIBE, Use.TRANSLATE}),
    ArtifactKind.INDEX: frozenset({Use.INDEX}),
}


@dataclass(frozen=True, order=True)
class ArtifactRevision:
    kind: ArtifactKind
    key: RevisionKey

    def __post_init__(self) -> None:
        if type(self.kind) is not ArtifactKind:
            raise ValueError("invalid_artifact_kind")


@dataclass(frozen=True)
class Citation:
    evidence_id: str
    source: RevisionKey
    reference: str
    snapshot_sha256: str
    locator: Locator
    authority: SourceKind


@dataclass(frozen=True)
class EvidenceBinding:
    """A trusted rights reviewer binds one claim and evidence pair to a component."""

    claim: RevisionKey
    evidence_id: str
    component: RevisionKey

    @property
    def id(self) -> str:
        return stable_id("workstation-evidence-v1", self.claim.id, self.evidence_id)


@dataclass(frozen=True)
class WorkstationEvidence:
    binding_id: str
    claim: RevisionKey
    version: str | None
    statement: str
    passage: str
    citation: Citation


@dataclass(frozen=True)
class ReviewedObservation:
    record: Observation
    reference: str
    authority: SourceKind


@dataclass(frozen=True)
class MultimodalAccess:
    record: WorkstationEvidence | ReviewedObservation
    embed: bool


@dataclass(frozen=True)
class Decision[T]:
    id: str
    assessment: T


@dataclass(frozen=True, order=True)
class Invalidation:
    artifact: ArtifactRevision
    decision_id: str
    reasons: tuple[str, ...]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DecisionJournal:
    """The host supplies authenticated human reviewer identities and their current roles."""

    def __init__(
        self, root: Path, *, reviewers: Mapping[str, frozenset[ReviewerRole]],
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._reviewers = {actor: frozenset(roles) for actor, roles in reviewers.items()}
        for actor, roles in self._reviewers.items():
            text(actor, limit=256)
            if any(type(role) is not ReviewerRole for role in roles):
                raise ValueError("invalid_reviewer_role")
        self._clock = clock
        self._store = Store(root)

    def __enter__(self) -> DecisionJournal:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._store.db.close()

    def _has_role(self, actor: str, role: ReviewerRole) -> bool:
        return role in self._reviewers.get(actor, frozenset())

    def _require(self, actor: str, role: ReviewerRole) -> None:
        if not self._has_role(actor, role):
            raise PermissionError("reviewer_not_authorized")

    def _revision(
        self, kind: str, key: RevisionKey, supersedes: str | None, record: dict[str, Any],
        actor: str, now: datetime, reason: str | None, rollback_to: str | None = None,
    ) -> None:
        data = {"record": record, "reason": reason, "rollback_to": rollback_to}
        if self._store.get(kind, key.id) is None:
            current = self._store.latest(kind, key.series)
            predecessor = current.data["record"]["key"]["revision"] if current else None
            if supersedes != predecessor:
                raise ValueError("current_predecessor_required")
            if current is not None and reason is None:
                raise ValueError("correction_reason_required")
            if reason is not None:
                text(reason)
        self._store.append(kind, key.id, key.series, actor, now, data)

    def add_source(self, source: SourceRevision, *, reviewer: str, reason: str | None = None) -> None:
        self._require(reviewer, ReviewerRole.EVIDENCE)
        with self._store.transaction(self._clock()) as now:
            if self._store.get("source_withdrawal", source.key.series):
                raise ValueError("source_withdrawn")
            self._revision("source", source.key, source.supersedes, asdict(source), reviewer, now, reason)

    def _source_problem(self, source: RevisionKey) -> str | None:
        if self._store.get("source_withdrawal", source.series):
            return "source_withdrawn"
        current = self._store.latest("source", source.series)
        if current is None or self._store.get("source", source.id) is None:
            return "source_unknown"
        return "source_superseded" if current.key != source.id else None

    def withdraw_source(self, source: RevisionKey, *, reviewer: str, reason: str) -> None:
        self._require(reviewer, ReviewerRole.EVIDENCE)
        text(reason)
        with self._store.transaction(self._clock()) as now:
            if self._store.get("source", source.id) is None:
                raise ValueError("source_unknown")
            self._store.append("source_withdrawal", source.series, source.series, reviewer, now, {
                "source": asdict(source), "reason": reason,
            })

    def add_evidence(self, evidence: EvidenceRecord, *, reviewer: str) -> str:
        self._require(reviewer, ReviewerRole.EVIDENCE)
        key = evidence.key
        with self._store.transaction(self._clock()) as now:
            problem = self._source_problem(key.source)
            if problem is not None:
                raise ValueError(problem)
            self._store.append("evidence", key.id, key.source.id, reviewer, now, asdict(evidence))
        return key.id

    def _citation(self, evidence: Entry) -> Citation | None:
        source_key = RevisionKey(**evidence.data["key"]["source"])
        source = self._store.get("source", source_key.id)
        if source is None or self._source_problem(source_key):
            return None
        record = source.data["record"]
        location = evidence.data["locator"]
        return Citation(
            evidence.key, source_key, record["reference"], record["snapshot_sha256"],
            Locator(LocatorKind(location["kind"]), location["anchor"], location["start"],
                    location["end"], location["page"]),
            SourceKind(record["kind"]),
        )

    def citation(self, evidence_id: str) -> Citation | None:
        """Resolve active provenance inside the local control channel."""
        with self._store.transaction(self._clock()):
            evidence = self._store.get("evidence", evidence_id)
            return self._citation(evidence) if evidence else None

    def bind_evidence(self, binding: EvidenceBinding, *, reviewer: str) -> str:
        self._require(reviewer, ReviewerRole.RIGHTS)
        with self._store.transaction(self._clock()) as now:
            if self._bound_evidence(binding) is None:
                raise ValueError("supported_evidence_and_matching_component_required")
            self._store.append("evidence_binding", binding.id, binding.claim.id, reviewer, now, asdict(binding))
        return binding.id

    def _bound_evidence(self, binding: EvidenceBinding) -> WorkstationEvidence | None:
        claim = self._store.get("claim", binding.claim.id)
        evidence = self._store.get("evidence", binding.evidence_id)
        component = self._store.latest("media", binding.component.series)
        if claim is None or evidence is None or component is None or component.key != binding.component.id:
            return None
        citation = self._citation(evidence)
        if citation is None or component.data["record"]["source"] != asdict(citation.source):
            return None
        assessment = self._evaluate_claim(binding.claim.id)
        if assessment.status != "supported" or binding.evidence_id not in assessment.support:
            return None
        record = claim.data["record"]
        return WorkstationEvidence(binding.id, binding.claim, record["product_version"], record["text"],
                                   evidence.data["passage"], citation)

    @contextmanager
    def workstation_evidence(
        self, ids: tuple[str, ...], scopes: tuple[RightsScope, ...],
    ) -> Iterator[tuple[WorkstationEvidence, ...]]:
        """Hold a journal snapshot through local presentation of approved material."""
        if not scopes or any(scope.use not in {Use.INDEX, Use.VIEW, Use.QUOTE} for scope in scopes):
            raise ValueError("invalid_workstation_use")
        with self._store.transaction(self._clock()) as now:
            approved = []
            for binding_id in ids:
                row = self._workstation_binding(binding_id)
                if row is not None and self._rights_for(row[1], scopes, now):
                    approved.append(row[0])
            yield tuple(approved)

    def _workstation_binding(self, binding_id: str) -> tuple[WorkstationEvidence, RevisionKey] | None:
        entry = self._store.get("evidence_binding", binding_id)
        if entry is None or not self._has_role(entry.actor, ReviewerRole.RIGHTS):
            return None
        data = entry.data
        binding = EvidenceBinding(RevisionKey(**data["claim"]), data["evidence_id"], RevisionKey(**data["component"]))
        record = self._bound_evidence(binding)
        return (record, binding.component) if record is not None else None

    def _rights_for(self, component: RevisionKey, scopes: tuple[RightsScope, ...], now: datetime) -> bool:
        return all(self._evaluate_rights(RightsRequest(component, scope), now).permitted for scope in scopes)

    def _observation_origin(self, record: Observation) -> ReviewedObservation | None:
        source = self._store.get("source", record.source.id)
        component = self._store.latest("media", record.component.series)
        if source is None or self._source_problem(record.source) or component is None or component.key != record.component.id:
            return None
        origin, media = source.data["record"], component.data["record"]
        if (origin["snapshot_sha256"] != record.snapshot_sha256 or media["source"] != asdict(record.source)
                or MediaKind(media["kind"]) not in MEDIA_KINDS[record.modality]):
            return None
        return ReviewedObservation(record, origin["reference"], SourceKind(origin["kind"]))

    def add_observation(self, record: Observation, *, reviewer: str, reason: str | None = None) -> str:
        """Admit an observation from a trusted human, independently of any grant for its use."""
        self._require(reviewer, ReviewerRole.EVIDENCE)
        with self._store.transaction(self._clock()) as now:
            if self._observation_origin(record) is None:
                raise ValueError("current_observation_source_required")
            current = self._store.latest("multimodal_observation", record.key.series)
            if current is not None:
                previous = observation(current.data["record"])
                if (previous.source.series, previous.component.series, previous.modality) != (
                    record.source.series, record.component.series, record.modality,
                ):
                    raise ValueError("observation_series_mismatch")
            self._revision("multimodal_observation", record.key, record.supersedes, asdict(record), reviewer, now, reason)
        return record.key.id

    def withdraw_observation(self, key: RevisionKey, *, reviewer: str, reason: str) -> None:
        self._withdraw("multimodal_observation", key.id, reviewer, ReviewerRole.EVIDENCE, reason)

    @contextmanager
    def multimodal_access(self, refs: tuple[tuple[Modality, str], ...], scope: RightsScope,
                          embedding_refs: frozenset[tuple[Modality, str]]) -> Iterator[dict[tuple[Modality, str], MultimodalAccess]]:
        """Hold the authoritative journal through ranking and private presentation."""
        if scope.use is not Use.INDEX or scope.platform != "multimodal-index" or len(refs) > 1024:
            raise ValueError("invalid_multimodal_scope")
        view, quote, embed = (replace(scope, use=use) for use in (Use.VIEW, Use.QUOTE, Use.EMBED))
        with self._store.transaction(self._clock()) as now:
            active = {}
            for ref in refs:
                modality, identifier = ref
                row = self._multimodal_record(modality, identifier)
                required = (scope, view, quote) if modality is Modality.CAPTION else (scope, view)
                if row is not None and self._rights_for(row[1], required, now):
                    active[ref] = MultimodalAccess(row[0], ref in embedding_refs and self._rights_for(row[1], (embed,), now))
            yield active

    def _multimodal_record(self, modality: Modality, identifier: str) -> tuple[WorkstationEvidence | ReviewedObservation, RevisionKey] | None:
        if modality is Modality.DOCUMENT:
            return self._workstation_binding(identifier)
        entry = self._store.get("multimodal_observation", identifier)
        if (entry is None or not self._has_role(entry.actor, ReviewerRole.EVIDENCE)
                or self._store.get("multimodal_observation_withdrawal", identifier) is not None):
            return None
        record = observation(entry.data["record"])
        head = self._store.latest("multimodal_observation", record.key.series)
        if modality is not record.modality or head is None or head.key != identifier:
            return None
        origin = self._observation_origin(record)
        return (origin, record.component) if origin is not None else None

    def add_claim(
        self, claim: ClaimRevision, *, reviewer: str, reason: str | None = None,
        rollback_to: str | None = None,
    ) -> None:
        self._require(reviewer, ReviewerRole.EVIDENCE)
        with self._store.transaction(self._clock()) as now:
            record = asdict(claim)
            if rollback_to is not None:
                old_key = RevisionKey(claim.key.namespace, claim.key.identifier, rollback_to)
                target = self._store.get("claim", old_key.id)
                comparable = {key: value for key, value in record.items() if key not in {"key", "supersedes"}}
                if (
                    target is None or claim.supersedes is None or rollback_to == claim.supersedes
                    or any(target.data["record"][key] != value for key, value in comparable.items())
                ):
                    raise ValueError("invalid_correction_rollback")
            self._revision("claim", claim.key, claim.supersedes, record, reviewer, now, reason, rollback_to)

    def add_review(self, review: Review, *, reviewer: str) -> None:
        self._require(reviewer, ReviewerRole.EVIDENCE)
        with self._store.transaction(self._clock()) as now:
            claim = self._store.latest("claim", review.claim.series)
            evidence = self._store.get("evidence", review.evidence_id)
            if claim is None or claim.key != review.claim.id or evidence is None:
                raise ValueError("current_claim_and_evidence_required")
            source_key = RevisionKey(**evidence.data["key"]["source"])
            problem = self._source_problem(source_key)
            if problem is not None:
                raise ValueError(problem)
            source = self._store.get("source", source_key.id)
            assert source is not None
            version = claim.data["record"]["product_version"]
            if version is not None and version != source.data["record"]["product_version"]:
                raise ValueError("product_version_mismatch")
            self._store.append("review", review.id, review.claim.id, reviewer, now, asdict(review))

    def _withdraw(self, kind: str, key: str, actor: str, role: ReviewerRole, reason: str) -> None:
        self._require(actor, role)
        text(reason)
        with self._store.transaction(self._clock()) as now:
            record = self._store.get(kind, key)
            if record is None:
                raise ValueError("unknown_record")
            self._store.append(f"{kind}_withdrawal", key, record.subject, actor, now, {"reason": reason})

    def withdraw_review(self, review_id: str, *, reviewer: str, reason: str) -> None:
        self._withdraw("review", review_id, reviewer, ReviewerRole.EVIDENCE, reason)

    def _evaluate_claim(self, claim_id: str) -> EvidenceDecision:
        claim = self._store.get("claim", claim_id)
        if claim is None:
            return EvidenceDecision("abstain", "claim_unknown")
        head = self._store.latest("claim", claim.subject)
        if head is None or head.key != claim_id:
            return EvidenceDecision("abstain", "claim_superseded")
        record = claim.data["record"]
        if record["kind"] == ClaimKind.UNVERIFIED_ASSERTION:
            return EvidenceDecision("abstain", "unverified_assertion")
        all_reviews = self._store.entries("review", claim_id)
        active = sorted(
            (review for review in all_reviews if not self._store.get("review_withdrawal", review.key)),
            key=lambda review: review.key,
        )
        if not active:
            return EvidenceDecision("abstain", "review_withdrawn" if all_reviews else "review_missing")
        supports: set[tuple[int, str]] = set()
        contradicts: set[tuple[int, str]] = set()
        scope = ClaimScope(record["scope"])
        scoped_support = False
        for review in active:
            if not self._has_role(review.actor, ReviewerRole.EVIDENCE):
                return EvidenceDecision("abstain", "reviewer_unavailable")
            evidence = self._store.get("evidence", review.data["evidence_id"])
            if evidence is None:
                return EvidenceDecision("abstain", "evidence_missing")
            problem = self._source_problem(RevisionKey(**evidence.data["key"]["source"]))
            if problem:
                return EvidenceDecision("abstain", problem)
            citation = self._citation(evidence)
            assert citation is not None
            ranked = (authority_rank(citation.authority, scope), evidence.key)
            if review.data["finding"] == Finding.SUPPORTS:
                supports.add(ranked)
                scoped_support |= has_scoped_authority(citation.authority, scope)
            elif review.data["finding"] == Finding.CONTRADICTS:
                contradicts.add(ranked)
        review_ids = tuple(item.key for item in active)
        positive = tuple(key for _, key in sorted(supports))
        negative = tuple(key for _, key in sorted(contradicts))
        if negative:
            status = "conflict" if positive else "contradicted"
            return EvidenceDecision(status, "contradictory_evidence", positive, negative, review_ids)
        if not positive or any(item.data["finding"] == Finding.INSUFFICIENT for item in active):
            return EvidenceDecision("abstain", "insufficient_review", reviews=review_ids)
        if record["kind"] == ClaimKind.FACT and not scoped_support:
            return EvidenceDecision("abstain", "source_authority_insufficient", reviews=review_ids)
        return EvidenceDecision("supported", "reviewed_evidence", positive, (), review_ids)

    def _decision(
        self, kind: str, subject: str, request: dict[str, Any], assessment: object, now: datetime,
    ) -> str:
        data = {"type": kind, "request": request, "assessment": assessment}
        key = stable_id("decision-v1", now.isoformat(), encode(data))
        self._store.append("decision", key, subject, "assessment", now, data)
        return key

    def assess_claim(self, claim: RevisionKey) -> Decision[EvidenceDecision]:
        with self._store.transaction(self._clock()) as now:
            result = self._evaluate_claim(claim.id)
            key = self._decision("claim", claim.id, {"claim_id": claim.id}, asdict(result), now)
            return Decision(key, result)

    def assess_exact_claims(
        self, expected: tuple[ClaimRevision, ...],
    ) -> tuple[tuple[Decision[EvidenceDecision], tuple[Citation, ...]], ...]:
        """Assess typed statements and resolve their citations in one journal snapshot."""
        snapshots = []
        with self._store.transaction(self._clock()) as now:
            for claim in expected:
                entry = self._store.get("claim", claim.key.id)
                record = entry.data["record"] if entry else {}
                matches = all(record.get(key) == value for key, value in asdict(claim).items()
                              if key != "supersedes")
                result = self._evaluate_claim(claim.key.id) if matches else EvidenceDecision("abstain", "claim_mismatch")
                citations = []
                for evidence_id in (*result.support, *result.contradictions):
                    evidence = self._store.get("evidence", evidence_id)
                    citation = self._citation(evidence) if evidence else None
                    if citation is not None:
                        citations.append(citation)
                key = self._decision("claim", claim.key.id, {"claim_id": claim.key.id}, asdict(result), now)
                snapshots.append((Decision(key, result), tuple(citations)))
        return tuple(snapshots)

    def add_media(self, media: MediaRevision, *, reviewer: str, reason: str | None = None) -> None:
        self._require(reviewer, ReviewerRole.RIGHTS)
        with self._store.transaction(self._clock()) as now:
            problem = self._source_problem(media.source)
            if problem:
                raise ValueError(problem)
            for component in media.components:
                head = self._store.latest("media", component.series)
                if component.series == media.key.series or head is None or head.key != component.id:
                    raise ValueError("current_distinct_component_required")
            self._revision("media", media.key, media.supersedes, asdict(media), reviewer, now, reason)

    def add_grant(self, grant: RightsGrant, *, reviewer: str) -> None:
        self._require(reviewer, ReviewerRole.RIGHTS)
        if grant.scope.use is Use.TRAIN:
            raise ValueError("training_disabled")
        with self._store.transaction(self._clock()) as now:
            component = self._store.latest("media", grant.component.series)
            if (
                component is None or component.key != grant.component.id
                or grant.holder not in component.data["record"]["holders"]
            ):
                raise ValueError("current_holder_required")
            problem = self._source_problem(RevisionKey(**component.data["record"]["source"]))
            if problem:
                raise ValueError(problem)
            self._store.append("rights_grant", grant.id, grant.component.id, reviewer, now, asdict(grant))

    def withdraw_grant(self, grant_id: str, *, reviewer: str, reason: str) -> None:
        self._withdraw("rights_grant", grant_id, reviewer, ReviewerRole.RIGHTS, reason)

    @staticmethod
    def _request(data: dict[str, Any]) -> RightsRequest:
        scope = data["scope"]
        return RightsRequest(
            RevisionKey(**data["component"]),
            RightsScope(Use(scope["use"]), scope["territory"], scope["platform"], scope["purpose"], scope["article_ref"]),
            tuple(data["attributions"]), data["disclose_synthetic_origin"],
        )

    def _holder_grants(
        self, request: RightsRequest, component_id: str, holder: str, now: datetime,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        scoped = [
            event for event in self._store.entries("rights_grant", component_id)
            if event.data["holder"] == holder and event.data["scope"] == asdict(request.scope)
        ]
        reasons: set[str] = set()
        allows: list[str] = []
        denied = False
        for event in scoped:
            if self._store.get("rights_grant_withdrawal", event.key):
                reasons.add("permission_withdrawn")
                continue
            grant = event.data
            if now >= datetime.fromisoformat(grant["expires_at"]):
                reasons.add("permission_expired")
            elif now < datetime.fromisoformat(grant["starts_at"]):
                reasons.add("permission_not_started")
            elif grant["consent"] == Consent.DENY:
                denied = True
            elif not self._has_role(event.actor, ReviewerRole.RIGHTS):
                reasons.add("rights_reviewer_unavailable")
            else:
                allows.append(event.key)
                if grant["restrictions"]:
                    reasons.add("restrictions_require_review")
                if grant["attribution"] and grant["attribution"] not in request.attributions:
                    reasons.add("attribution_missing")
        if denied:
            return (), ("permission_denied",)
        if not allows:
            return (), tuple(sorted(reasons)) or ("permission_missing",)
        conditions = reasons & {"restrictions_require_review", "attribution_missing"}
        return tuple(sorted(allows)), tuple(sorted(conditions))

    def _evaluate_rights(self, request: RightsRequest, now: datetime) -> RightsDecision:
        if request.scope.use is Use.TRAIN:
            return RightsDecision(False, findings=(RightsFinding(request.component.id, "training_disabled"),))
        pending = [request.component]
        seen: set[str] = set()
        grants: set[str] = set()
        findings: set[RightsFinding] = set()
        while pending:
            key = pending.pop()
            if key.id in seen:
                continue
            if len(seen) >= 256:
                return RightsDecision(False, findings=(RightsFinding(request.component.id, "component_limit"),))
            seen.add(key.id)
            component = self._store.get("media", key.id)
            head = self._store.latest("media", key.series)
            if component is None or head is None or head.key != key.id:
                findings.add(RightsFinding(key.id, "component_unknown" if component is None else "component_superseded"))
                continue
            record = component.data["record"]
            problem = self._source_problem(RevisionKey(**record["source"]))
            if problem:
                findings.add(RightsFinding(key.id, problem))
                continue
            embargo = record["embargo_until"]
            if embargo and now < datetime.fromisoformat(embargo):
                findings.add(RightsFinding(key.id, "embargoed"))
            if request.scope.use is Use.REPRODUCE:
                if record["kind"] in {MediaKind.ARTWORK, MediaKind.FOOTAGE, MediaKind.DERIVATIVE} and not record[
                    "alternative_description"
                ]:
                    findings.add(RightsFinding(key.id, "alternative_description_missing"))
                if record["synthetic"] and not request.disclose_synthetic_origin:
                    findings.add(RightsFinding(key.id, "synthetic_disclosure_missing"))
            if not record["holders"]:
                findings.add(RightsFinding(key.id, "holder_unknown"))
            for holder in record["holders"]:
                matches, reasons = self._holder_grants(request, key.id, holder, now)
                grants.update(matches)
                findings.update(RightsFinding(key.id, reason) for reason in reasons)
            pending.extend(RevisionKey(**part) for part in record["components"])
        return RightsDecision(not findings, tuple(sorted(grants)) if not findings else (), tuple(sorted(findings)))

    def assess_rights(self, request: RightsRequest) -> Decision[RightsDecision]:
        with self._store.transaction(self._clock()) as now:
            result = self._evaluate_rights(request, now)
            key = self._decision("rights", request.component.id, asdict(request), asdict(result), now)
            return Decision(key, result)

    def supported_claim_citations(
        self, expected: tuple[ClaimRevision, ...], scope: RightsScope,
        source_requests: Mapping[RevisionKey, RightsRequest],
    ) -> tuple[tuple[Citation, ...], ...]:
        """Resolve exact, supported claims and source-bound viewing rights together."""
        if scope.use is not Use.VIEW:
            raise ValueError("evidence_view_scope_required")
        with self._store.transaction(self._clock()) as now:
            permitted: dict[RevisionKey, bool] = {}
            results: list[tuple[Citation, ...]] = []
            for claim in expected:
                entry = self._store.get("claim", claim.key.id)
                record = entry.data["record"] if entry else {}
                matches = all(record.get(key) == value for key, value in asdict(claim).items() if key != "supersedes")
                result = self._evaluate_claim(claim.key.id) if matches else None
                citations = []
                if result and result.status == "supported":
                    for evidence_id in result.support:
                        evidence = self._store.get("evidence", evidence_id)
                        citation = self._citation(evidence) if evidence else None
                        if citation is None:
                            break
                        source = citation.source
                        if source not in permitted:
                            request = source_requests.get(source)
                            component = self._store.get("media", request.component.id) if request and request.scope == scope else None
                            permitted[source] = bool(
                                request and component and RevisionKey(**component.data["record"]["source"]) == source
                                and self._evaluate_rights(request, now).permitted
                            )
                        if not permitted[source]:
                            break
                        citations.append(citation)
                results.append(tuple(citations) if result and len(citations) == len(result.support) else ())
            return tuple(results)

    def _invalid_reasons(self, key: str, now: datetime) -> tuple[str, ...]:
        event = self._store.get("decision", key)
        if event is None:
            return ("decision_unknown",)
        previous = event.data["assessment"]
        if event.data["type"] == "claim":
            if previous["status"] != "supported":
                return ("decision_not_usable",)
            claim = self._evaluate_claim(event.data["request"]["claim_id"])
            if claim.status != "supported":
                return (claim.reason,)
            return ("evidence_basis_changed",) if encode(asdict(claim)) != encode(previous) else ()
        if not previous["permitted"]:
            return ("decision_not_usable",)
        rights = self._evaluate_rights(self._request(event.data["request"]), now)
        if not rights.permitted:
            return tuple(sorted({finding.reason for finding in rights.findings}))
        return ("rights_basis_changed",) if encode(asdict(rights)) != encode(previous) else ()

    def track(self, artifact: ArtifactRevision, decisions: tuple[str, ...], *, reviewer: str) -> None:
        self._require(reviewer, ReviewerRole.EVIDENCE)
        dependencies = tuple(sorted(set(decisions)))
        if not dependencies:
            raise ValueError("decision_required")
        key = stable_id("artifact-v1", artifact.kind, artifact.key.id)
        with self._store.transaction(self._clock()) as now:
            if any(self._invalid_reasons(item, now) for item in dependencies):
                raise ValueError("current_decision_required")
            required = ARTIFACT_RIGHTS.get(artifact.kind)
            if required:
                receipts = [self._store.get("decision", item) for item in dependencies]
                if not any(
                    receipt is not None and receipt.data["type"] == "rights"
                    and receipt.data["request"]["scope"]["use"] in required for receipt in receipts
                ):
                    raise ValueError("artifact_rights_required")
            self._store.append("artifact", key, artifact.key.series, reviewer, now, {
                "artifact": asdict(artifact), "decisions": dependencies,
            })

    def invalidations(self) -> tuple[Invalidation, ...]:
        with self._store.transaction(self._clock()) as now:
            invalidated = []
            reasons: dict[str, tuple[str, ...]] = {}
            for entry in self._store.entries("artifact"):
                data = entry.data["artifact"]
                artifact = ArtifactRevision(ArtifactKind(data["kind"]), RevisionKey(**data["key"]))
                for decision in entry.data["decisions"]:
                    if decision not in reasons:
                        reasons[decision] = self._invalid_reasons(decision, now)
                    if reasons[decision]:
                        invalidated.append(Invalidation(artifact, decision, reasons[decision]))
            return tuple(sorted(invalidated))

    def history(self, *, after: int = 0, limit: int = 100) -> tuple[Entry, ...]:
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("invalid_history_range")
        return self._store.history(after, limit)

    def permits_media_snapshot(
        self, source: RevisionKey, snapshot_sha256: str, component: RevisionKey,
        requests: tuple[RightsRequest, ...],
    ) -> bool:
        """Authorize exact media bytes and uses in a single current rights snapshot."""
        if not requests or any(request.component != component for request in requests):
            return False
        with self._store.transaction(self._clock()) as now:
            origin = self._store.get("source", source.id)
            media = self._store.get("media", component.id)
            return bool(
                origin and media and not self._source_problem(source)
                and origin.data["record"]["snapshot_sha256"] == snapshot_sha256
                and RevisionKey(**media.data["record"]["source"]) == source
                and all(self._evaluate_rights(request, now).permitted for request in requests)
            )
