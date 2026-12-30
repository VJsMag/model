"""Immutable contracts for the local evidence journal."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
import re

from .evidence import stable_id


def text(value: str, *, limit: int = 1024) -> None:
    if type(value) is not str or len(value) > limit or not value.strip() or "\x00" in value:
        raise ValueError("invalid_text")
    try:
        if len(value.encode("utf-8")) <= limit:
            return
    except UnicodeError:
        pass
    raise ValueError("invalid_text")


@dataclass(frozen=True, order=True)
class RevisionKey:
    namespace: str
    identifier: str
    revision: str

    def __post_init__(self) -> None:
        for value in (self.namespace, self.identifier, self.revision):
            text(value, limit=256)

    @property
    def series(self) -> str:
        return stable_id("series-v1", self.namespace, self.identifier)

    @property
    def id(self) -> str:
        return stable_id("revision-v1", self.series, self.revision)


class SourceKind(StrEnum):
    OFFICIAL_DOCUMENTATION = "official_documentation"
    MANUFACTURER = "manufacturer"
    STANDARD = "standard"
    ARTIST = "original_artist"
    EVENT = "original_event"
    INTERVIEW = "interview"
    ACADEMIC = "academic"
    SPECIALIST = "specialist"
    COMMUNITY = "community"
    REPRODUCED_TEST = "reproduced_test"


class ClaimScope(StrEnum):
    TECHNICAL = "technical"
    CREDIT = "credit"
    HISTORY = "history"


class ClaimKind(StrEnum):
    FACT = "fact"
    VENDOR_CLAIM = "vendor_claim"
    ARTIST_STATEMENT = "artist_statement"
    INTERPRETATION = "interpretation"
    COMMUNITY_REPORT = "community_report"
    UNVERIFIED_ASSERTION = "unverified_assertion"


_AUTHORITY = {
    ClaimScope.TECHNICAL: (
        SourceKind.STANDARD, SourceKind.REPRODUCED_TEST, SourceKind.OFFICIAL_DOCUMENTATION,
        SourceKind.MANUFACTURER, SourceKind.ACADEMIC, SourceKind.SPECIALIST, SourceKind.INTERVIEW,
    ),
    ClaimScope.CREDIT: (
        SourceKind.ARTIST, SourceKind.EVENT, SourceKind.INTERVIEW, SourceKind.OFFICIAL_DOCUMENTATION,
        SourceKind.ACADEMIC, SourceKind.SPECIALIST,
    ),
    ClaimScope.HISTORY: (
        SourceKind.EVENT, SourceKind.ARTIST, SourceKind.ACADEMIC, SourceKind.INTERVIEW,
        SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.SPECIALIST,
    ),
}


def authority_rank(kind: SourceKind, scope: ClaimScope) -> int:
    """Lower values sort first. Ordering never resolves a contradiction."""
    ranking = _AUTHORITY[scope]
    return ranking.index(kind) if kind in ranking else len(ranking)


def has_scoped_authority(kind: SourceKind, scope: ClaimScope) -> bool:
    return kind in _AUTHORITY[scope]


@dataclass(frozen=True)
class SourceRevision:
    key: RevisionKey
    reference: str
    kind: SourceKind
    publisher: str
    snapshot_sha256: str
    locale: str
    published_on: date | None = None
    accessed_on: date | None = None
    verified_on: date | None = None
    product_version: str | None = None
    supersedes: str | None = None

    def __post_init__(self) -> None:
        for value in (self.reference, self.publisher, self.locale):
            text(value)
        if type(self.kind) is not SourceKind or not re.fullmatch(r"[a-f0-9]{64}", self.snapshot_sha256):
            raise ValueError("invalid_source")
        if any(value is not None and type(value) is not date for value in (
            self.published_on, self.accessed_on, self.verified_on,
        )):
            raise ValueError("invalid_source_date")
        for optional in (self.product_version, self.supersedes):
            if optional is not None:
                text(optional, limit=256)


class LocatorKind(StrEnum):
    HEADING = "heading"
    PAGE = "page"
    TIME = "time"


@dataclass(frozen=True)
class Locator:
    kind: LocatorKind
    anchor: str
    start: int
    end: int
    page: int | None = None

    def __post_init__(self) -> None:
        text(self.anchor, limit=512)
        if (
            type(self.kind) is not LocatorKind
            or type(self.start) is not int or type(self.end) is not int or not 0 <= self.start < self.end
        ):
            raise ValueError("invalid_locator")
        if self.kind is LocatorKind.PAGE:
            if type(self.page) is not int or self.page < 1:
                raise ValueError("invalid_page")
        elif self.page is not None:
            raise ValueError("invalid_page")


@dataclass(frozen=True)
class EvidenceKey:
    source: RevisionKey
    file: str
    agent: str
    wave: str
    row: int
    external_id: str

    def __post_init__(self) -> None:
        for value in (self.file, self.agent, self.wave, self.external_id):
            text(value, limit=512)
        if type(self.row) is not int or self.row < 1:
            raise ValueError("invalid_import_row")

    @property
    def id(self) -> str:
        return stable_id(
            "evidence-key-v1", self.source.id, self.file, self.agent, self.wave, str(self.row), self.external_id,
        )


@dataclass(frozen=True)
class EvidenceRecord:
    key: EvidenceKey
    locator: Locator
    passage: str

    def __post_init__(self) -> None:
        text(self.passage, limit=8192)
        if self.locator.kind is not LocatorKind.TIME and self.locator.end - self.locator.start != len(self.passage):
            raise ValueError("locator_length_mismatch")


@dataclass(frozen=True)
class ClaimRevision:
    key: RevisionKey
    text: str
    kind: ClaimKind
    scope: ClaimScope
    product_version: str | None = None
    limitations: str | None = None
    supersedes: str | None = None

    def __post_init__(self) -> None:
        text(self.text)
        if type(self.kind) is not ClaimKind or type(self.scope) is not ClaimScope:
            raise ValueError("invalid_claim")
        for value in (self.product_version, self.limitations, self.supersedes):
            if value is not None:
                text(value)


class Finding(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    INSUFFICIENT = "insufficient"


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True)
class Review:
    id: str
    claim: RevisionKey
    evidence_id: str
    finding: Finding
    confidence: Confidence
    rationale: str

    def __post_init__(self) -> None:
        for value in (self.id, self.evidence_id, self.rationale):
            text(value)
        if type(self.finding) is not Finding or type(self.confidence) is not Confidence:
            raise ValueError("invalid_review")


@dataclass(frozen=True)
class EvidenceDecision:
    status: str
    reason: str
    support: tuple[str, ...] = ()
    contradictions: tuple[str, ...] = ()
    reviews: tuple[str, ...] = ()
