"""Exact-scope journal review for camera, software and standard statements."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from enum import StrEnum
import json

from .decision_journal import Citation, DecisionJournal
from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, RevisionKey, SourceKind, text


class SpecificationKind(StrEnum):
    CAMERA = "camera_firmware"
    SOFTWARE = "software_release"
    STANDARD = "delivery_standard_edition"


_AUTHORITIES = {
    SpecificationKind.CAMERA: frozenset({SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.MANUFACTURER}),
    SpecificationKind.SOFTWARE: frozenset({SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.MANUFACTURER}),
    SpecificationKind.STANDARD: frozenset({SourceKind.STANDARD}),
}


@dataclass(frozen=True)
class Specification:
    kind: SpecificationKind
    subject: str
    version: str
    configuration: str
    topic: str
    statement: str
    checked_on: date
    review_by: date

    def __post_init__(self) -> None:
        if type(self.kind) is not SpecificationKind or type(self.checked_on) is not date or type(self.review_by) is not date:
            raise ValueError("exact_specification_kind_and_review_dates_required")
        if self.checked_on >= self.review_by:
            raise ValueError("nonempty_specification_review_window_required")
        for value in (self.subject, self.version, self.topic):
            text(value, limit=128)
            if value.strip().casefold() in {"unknown", "unspecified", "latest", "current", "*"}:
                raise ValueError("exact_specification_identity_required")
        text(self.configuration, limit=256)
        if self.configuration.strip().casefold() in {"unknown", "unspecified", "any", "*"}:
            raise ValueError("exact_specification_configuration_required")
        text(self.statement, limit=1024)

    @property
    def source_scope(self) -> str:
        # Journal review binds this exact source scope. A nearby model, version or mode is a separate scope.
        return "film-v1-" + stable_id(self.kind, self.subject, self.version, self.configuration)

    def claim(self, *, supersedes: str | None = None) -> ClaimRevision:
        series = stable_id(self.source_scope, self.topic)
        revision = stable_id("film-specification-v1", json.dumps(asdict(self), sort_keys=True, default=date.isoformat))
        return ClaimRevision(RevisionKey("film-specification", series, revision), self.statement, ClaimKind.FACT,
                             ClaimScope.TECHNICAL, self.source_scope, self.configuration, supersedes)


@dataclass(frozen=True)
class SpecificationAnswer:
    status: str
    reason: str
    statement: str | None = None
    citations: tuple[Citation, ...] = ()


def reviewed_specification(spec: Specification, *, on: date, journal: DecisionJournal | None,
                           can_view_source: Callable[[RevisionKey], bool]) -> SpecificationAnswer:
    """Return a reviewed exact statement only from currently authorized source revisions."""
    if type(on) is not date:
        raise ValueError("current_review_date_required")
    if not spec.checked_on <= on < spec.review_by:
        return SpecificationAnswer("unknown", "review_window_unavailable")
    if journal is None:
        return SpecificationAnswer("unknown", "review_journal_required")
    ((decision, citations),) = journal.assess_exact_claims((spec.claim(),))
    if decision.assessment.status != "supported":
        return SpecificationAnswer("unknown", decision.assessment.reason)
    if not citations or not all(can_view_source(item.source) is True for item in citations):
        return SpecificationAnswer("unknown", "source_view_permission_required")
    authoritative = tuple(item for item in citations if item.authority in _AUTHORITIES[spec.kind]
                          and item.evidence_id in decision.assessment.support)
    if not authoritative:
        return SpecificationAnswer("unknown", "exact_primary_source_required")
    return SpecificationAnswer("reviewed_documentation", "current_exact_scope", spec.statement, authoritative)
