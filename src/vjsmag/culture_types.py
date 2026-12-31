"""Versioned cultural entities, attribution and archival metadata."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from enum import StrEnum
import json
import re
from typing import ClassVar
from urllib.parse import urlsplit
from unicodedata import normalize, combining

from .archive import Capture, restoration_status
from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, Confidence, RevisionKey, text


def identifier(value: str) -> None:
    if type(value) is not str or len(value) > 96 or not re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", value):
        raise ValueError("invalid_cultural_identifier")


def day(value: date | None) -> None:
    if value is not None and type(value) is not date:
        raise ValueError("invalid_cultural_date")


def language(value: str) -> None:
    if type(value) is not str or len(value) > 40 or not re.fullmatch(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*", value):
        raise ValueError("invalid_cultural_language")


def web_url(value: str | None) -> None:
    if value is None:
        return
    text(value, limit=1024)
    url = urlsplit(value)
    if (url.scheme not in {"https", "http"} or not url.hostname or url.username is not None
            or url.password is not None or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value)):
        raise ValueError("invalid_cultural_url")
    if url.port is not None and not 1 <= url.port <= 65535:
        raise ValueError("invalid_cultural_url")


def lookup_key(value: str) -> str:
    """Fold accents and case for lookup while keeping the original label on the record."""
    text(value)
    value = normalize("NFKD", value.casefold())
    return " ".join("".join(c for c in value if not combining(c)).split())


@dataclass(frozen=True)
class DateSpan:
    start: date | None
    end: date | None
    approximate: bool = False

    def __post_init__(self) -> None:
        day(self.start)
        day(self.end)
        if ((self.start is None and self.end is None) or (self.start and self.end and self.end < self.start)
                or type(self.approximate) is not bool):
            raise ValueError("invalid_cultural_date_span")

    def contains(self, value: date) -> bool:
        return (self.start is None or value >= self.start) and (self.end is None or value <= self.end)

    def overlaps(self, other: DateSpan) -> bool:
        return (self.end is None or other.start is None or self.end >= other.start) and (
            other.end is None or self.start is None or other.end >= self.start
        )


class NameKind(StrEnum):
    PRIMARY = "primary"
    ALIAS = "alias"
    HISTORICAL = "historical"
    PSEUDONYM = "pseudonym"


@dataclass(frozen=True)
class Name:
    spelling: str
    language: str
    kind: NameKind = NameKind.PRIMARY
    during: DateSpan | None = None

    def __post_init__(self) -> None:
        text(self.spelling, limit=256)
        language(self.language)
        if type(self.kind) is not NameKind or self.during is not None and type(self.during) is not DateSpan:
            raise ValueError("invalid_cultural_name")


class NodeKind(StrEnum):
    PERSON = "person"
    ARTIST = "artist"
    VJ = "vj"
    PSEUDONYM = "pseudonym"
    COLLECTIVE = "collective"
    WORK = "work"
    PERFORMANCE = "performance"
    INSTALLATION = "installation"
    FESTIVAL = "festival"
    EDITION = "edition"
    VENUE = "venue"
    MOVEMENT = "movement"
    TECHNIQUE = "technique"
    INSTITUTION = "institution"
    TECHNOLOGY = "technology"
    HISTORICAL_CONTEXT = "historical_context"
    INTERVIEW = "interview"
    RECORDING = "recording"
    PUBLICATION = "publication"


PEOPLE = frozenset({NodeKind.PERSON, NodeKind.ARTIST, NodeKind.VJ})
ACTORS = PEOPLE | {NodeKind.PSEUDONYM, NodeKind.COLLECTIVE}
OCCURRENCES = frozenset({NodeKind.PERFORMANCE, NodeKind.INSTALLATION})
WORKS = frozenset({NodeKind.WORK, NodeKind.INSTALLATION, NodeKind.RECORDING})


@dataclass(frozen=True, kw_only=True)
class Record:
    id: str
    revision: str
    previous: str | None = None
    record_type: ClassVar[str]

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.revision)
        if self.previous is not None:
            identifier(self.previous)
        if self.revision == self.previous:
            raise ValueError("self_referencing_cultural_revision")

    def candidate(self) -> dict:
        return {"schema_version": 1, "record_type": self.record_type, **asdict(self)}

    def claim(self, *, supersedes: str | None = None) -> ClaimRevision:
        digest = stable_id("cultural-statement-v1", canonical(self.candidate()))
        kind = ClaimKind.FACT
        if isinstance(self, Relation):
            kind = {
                Attribution.DOCUMENTED: ClaimKind.FACT, Attribution.REPORTED: ClaimKind.ARTIST_STATEMENT,
                Attribution.INTERPRETATION: ClaimKind.INTERPRETATION,
            }[self.attribution]
        scope = ClaimScope.CREDIT if isinstance(self, Identity) or (
            isinstance(self, Relation) and self.predicate in CREDIT_PREDICATES
        ) else ClaimScope.HISTORY
        return ClaimRevision(RevisionKey(f"culture-{self.record_type}", self.id, digest),
                             f"Cultural {self.record_type} {self.id}/{self.revision}", kind, scope,
                             limitations=digest, supersedes=supersedes)


def canonical(record: object) -> str:
    def encode(value: object) -> str:
        if type(value) is date:
            return value.isoformat()
        raise TypeError("invalid_cultural_json_value")

    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=encode, allow_nan=False)


@dataclass(frozen=True, kw_only=True)
class Node(Record):
    record_type: ClassVar[str] = "node"
    kind: NodeKind
    names: tuple[Name, ...]
    dates: DateSpan | None = None
    canonical_url: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        if (type(self.kind) is not NodeKind or not self.names or len(self.names) > 32
                or any(type(name) is not Name for name in self.names) or len(self.names) != len(set(self.names))
                or self.dates is not None and type(self.dates) is not DateSpan):
            raise ValueError("invalid_cultural_node")
        web_url(self.canonical_url)
        ordered = tuple(sorted(self.names, key=lambda value: (value.kind != NameKind.PRIMARY, canonical(asdict(value)))))
        object.__setattr__(self, "names", ordered)


class Predicate(StrEnum):
    EDITION_OF = "edition_of"
    PART_OF = "part_of_edition"
    HELD_AT = "held_at"
    VISUALS_BY = "visuals_by"
    VISUAL_PERFORMER = "visual_performer"
    COLLABORATOR = "collaborator"
    AUDIO_BY = "audio_by"
    CREATED_BY = "created_by"
    AUTHORED_BY = "authored_by"
    FEATURES = "features"
    INTERVIEW_SUBJECT = "interview_subject"
    INTERVIEWED_BY = "interviewed_by"
    RECORDING_OF = "recording_of"
    USES_TECHNIQUE = "uses_technique"
    INFLUENCED_BY = "influenced_by"
    PSEUDONYM_OF = "pseudonym_of"
    MEMBER_OF = "member_of"
    LINKS_TO = "links_to"
    SUPERSEDES = "supersedes"


PERFORMANCE_CREDITS = frozenset({Predicate.VISUALS_BY, Predicate.VISUAL_PERFORMER, Predicate.COLLABORATOR, Predicate.AUDIO_BY})
CREDIT_PREDICATES = PERFORMANCE_CREDITS | {Predicate.CREATED_BY, Predicate.AUTHORED_BY, Predicate.PSEUDONYM_OF}
REPORTABLE_PREDICATES = PERFORMANCE_CREDITS | {Predicate.CREATED_BY, Predicate.AUTHORED_BY, Predicate.INFLUENCED_BY}
_FEATURE_TARGETS = ACTORS | OCCURRENCES | WORKS | {NodeKind.EDITION, NodeKind.FESTIVAL, NodeKind.INTERVIEW, NodeKind.MOVEMENT}
_SIGNATURES = {
    Predicate.EDITION_OF: ({NodeKind.EDITION}, {NodeKind.FESTIVAL}),
    Predicate.PART_OF: (OCCURRENCES, {NodeKind.EDITION}),
    Predicate.HELD_AT: (OCCURRENCES | {NodeKind.EDITION}, {NodeKind.VENUE}),
    **{predicate: (OCCURRENCES, ACTORS) for predicate in PERFORMANCE_CREDITS},
    Predicate.CREATED_BY: (WORKS, ACTORS),
    Predicate.AUTHORED_BY: ({NodeKind.PUBLICATION}, ACTORS),
    Predicate.FEATURES: ({NodeKind.PUBLICATION}, _FEATURE_TARGETS),
    Predicate.INTERVIEW_SUBJECT: ({NodeKind.INTERVIEW}, ACTORS),
    Predicate.INTERVIEWED_BY: ({NodeKind.INTERVIEW}, ACTORS),
    Predicate.RECORDING_OF: ({NodeKind.RECORDING}, OCCURRENCES | {NodeKind.INTERVIEW}),
    Predicate.USES_TECHNIQUE: (OCCURRENCES | WORKS, {NodeKind.TECHNIQUE}),
    Predicate.INFLUENCED_BY: (ACTORS | OCCURRENCES | WORKS | {NodeKind.MOVEMENT}, ACTORS | WORKS | {NodeKind.MOVEMENT}),
    Predicate.PSEUDONYM_OF: ({NodeKind.PSEUDONYM}, PEOPLE),
    Predicate.MEMBER_OF: (PEOPLE, {NodeKind.COLLECTIVE}),
    Predicate.LINKS_TO: ({NodeKind.PUBLICATION}, {NodeKind.PUBLICATION}),
    Predicate.SUPERSEDES: ({NodeKind.PUBLICATION}, {NodeKind.PUBLICATION}),
}


class Attribution(StrEnum):
    DOCUMENTED = "documented"
    REPORTED = "reported"
    INTERPRETATION = "interpretation"


@dataclass(frozen=True, kw_only=True)
class Relation(Record):
    record_type: ClassVar[str] = "relation"
    subject: str
    predicate: Predicate
    object: str
    attribution: Attribution = Attribution.DOCUMENTED
    confidence: Confidence = Confidence.MEDIUM
    during: DateSpan | None = None
    language: str = "und"
    credited_as: str | None = None
    role: str | None = None
    exclusive_slot: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        identifier(self.subject)
        identifier(self.object)
        language(self.language)
        if (self.subject == self.object or type(self.predicate) is not Predicate or type(self.attribution) is not Attribution
                or type(self.confidence) is not Confidence or self.during is not None and type(self.during) is not DateSpan):
            raise ValueError("invalid_cultural_relation")
        if (self.attribution is Attribution.REPORTED and self.predicate not in REPORTABLE_PREDICATES
                or self.attribution is Attribution.INTERPRETATION and self.predicate is not Predicate.INFLUENCED_BY):
            raise ValueError("invalid_attribution_for_predicate")
        for value in (self.credited_as, self.role):
            if value is not None:
                text(value, limit=256)
        if self.exclusive_slot is not None:
            identifier(self.exclusive_slot)

    def connects(self, subject: NodeKind, target: NodeKind) -> bool:
        left, right = _SIGNATURES[self.predicate]
        return subject in left and target in right


class IdentityAction(StrEnum):
    MERGE = "merge"
    SPLIT = "split"


class IdentityBasis(StrEnum):
    CORROBORATED = "corroborated"
    HUMAN_REVIEW = "human_review"


@dataclass(frozen=True, kw_only=True)
class Identity(Record):
    record_type: ClassVar[str] = "identity"
    left: str
    right: str
    action: IdentityAction
    basis: IdentityBasis

    def __post_init__(self) -> None:
        super().__post_init__()
        identifier(self.left)
        identifier(self.right)
        if self.left == self.right or type(self.action) is not IdentityAction or type(self.basis) is not IdentityBasis:
            raise ValueError("invalid_identity_resolution")
        left, right = sorted((self.left, self.right))
        object.__setattr__(self, "left", left)
        object.__setattr__(self, "right", right)


class TurnKind(StrEnum):
    QUESTION = "question"
    ANSWER = "answer"


@dataclass(frozen=True, kw_only=True)
class InterviewTurn(Record):
    record_type: ClassVar[str] = "interview_turn"
    interview: str
    speaker: str
    position: int
    kind: TurnKind
    language: str
    summary: str

    def __post_init__(self) -> None:
        super().__post_init__()
        identifier(self.interview)
        identifier(self.speaker)
        language(self.language)
        text(self.summary, limit=512)
        if type(self.position) is not int or self.position < 1 or type(self.kind) is not TurnKind:
            raise ValueError("invalid_interview_turn")


class PublicationForm(StrEnum):
    ORIGINAL = "original_publication"
    EDITION = "later_edition"
    CAPTURE = "archival_capture"
    RECONSTRUCTION = "reconstruction"


class AssetStatus(StrEnum):
    AVAILABLE = "available"
    MISSING = "missing"
    UNKNOWN = "unknown"


class MatchState(StrEnum):
    CONFIRMED = "confirmed"
    PROVISIONAL = "provisional"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


@dataclass(frozen=True, kw_only=True)
class Preservation(Record):
    record_type: ClassVar[str] = "preservation"
    publication: str
    form: PublicationForm
    status: AssetStatus
    match: MatchState = MatchState.UNKNOWN
    related_publication: str | None = None
    original_url: str | None = None
    archived_url: str | None = None
    canonical_candidate: str | None = None
    platform: str | None = None
    captured_on: date | None = None
    written_on: date | None = None
    published_on: date | None = None
    historical_dates: DateSpan | None = None
    observed_credit: str | None = None
    checksum: str | None = None
    uncertainty: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        identifier(self.publication)
        if self.related_publication is not None:
            identifier(self.related_publication)
        if (self.publication == self.related_publication or type(self.form) is not PublicationForm
                or type(self.status) is not AssetStatus or type(self.match) is not MatchState
                or self.historical_dates is not None and type(self.historical_dates) is not DateSpan):
            raise ValueError("invalid_preservation_record")
        for value in (self.original_url, self.archived_url, self.canonical_candidate):
            web_url(value)
        for stamp in (self.captured_on, self.written_on, self.published_on):
            day(stamp)
        for label in (self.platform, self.observed_credit, self.uncertainty):
            if label is not None:
                text(label, limit=512)
        if self.checksum is not None and not re.fullmatch(r"[a-f0-9]{64}", self.checksum):
            raise ValueError("invalid_preservation_checksum")
        if self.match is MatchState.CONFIRMED and self.related_publication is None:
            raise ValueError("confirmed_match_requires_explicit_target")

    def restore_status(self, raw: bytes | None) -> str:
        """Check already authorized local bytes; the method never fetches or restores anything."""
        capture = Capture(self.original_url or "", self.captured_on.isoformat() if self.captured_on else None,
                          self.archived_url, self.checksum)
        return restoration_status(capture, raw)
