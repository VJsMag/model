"""Private audiovisual history candidates and evidence-bound claim revisions."""

from dataclasses import asdict, dataclass, field
from datetime import date
from enum import StrEnum
import re
from typing import Any, ClassVar

from .culture_types import DateSpan, Node, canonical, day, identifier, language
from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, RevisionKey, SourceKind, text


class Topic(StrEnum):
    VISUAL_MUSIC = "visual_music"
    EXPERIMENTAL_FILM = "experimental_film"
    EXPANDED_CINEMA = "expanded_cinema"
    VIDEO_SYNTHESIS = "video_synthesis"
    VIDEO_ART = "video_art"
    VJ_CULTURE = "vj_culture"
    LIVE_CINEMA = "live_cinema"
    INTERACTIVE_INSTALLATION = "interactive_installation"
    GENERATIVE_ART = "generative_art"
    AUDIOVISUAL_COMPOSITION = "audiovisual_composition"
    IMMERSIVE_MEDIA = "immersive_media"
    DEMOSCENE = "demoscene"
    MEDIA_ART = "media_art"


class SourceRole(StrEnum):
    PRIMARY = "primary_documentation"
    TESTIMONY = "artist_testimony"
    SCHOLARSHIP = "academic_scholarship"
    CRITICISM = "critical_interpretation"
    PROMOTION = "promotional_language"


AUTHORITIES: dict[SourceRole, frozenset[SourceKind]] = {
    SourceRole.PRIMARY: frozenset({SourceKind.ARTIST, SourceKind.EVENT, SourceKind.OFFICIAL_DOCUMENTATION}),
    SourceRole.TESTIMONY: frozenset({SourceKind.ARTIST, SourceKind.INTERVIEW}),
    SourceRole.SCHOLARSHIP: frozenset({SourceKind.ACADEMIC}),
    SourceRole.CRITICISM: frozenset({SourceKind.SPECIALIST, SourceKind.ACADEMIC}),
    SourceRole.PROMOTION: frozenset({SourceKind.ARTIST, SourceKind.EVENT, SourceKind.OFFICIAL_DOCUMENTATION,
                                     SourceKind.MANUFACTURER}),
}

_READING_ROLES = frozenset({SourceRole.SCHOLARSHIP, SourceRole.CRITICISM})
_DOCUMENTARY_ROLES = frozenset({SourceRole.PRIMARY, SourceRole.TESTIMONY, SourceRole.SCHOLARSHIP})

CLASSIFICATION = {
    SourceRole.PRIMARY: ClaimKind.FACT,
    SourceRole.TESTIMONY: ClaimKind.ARTIST_STATEMENT,
    SourceRole.SCHOLARSHIP: ClaimKind.INTERPRETATION,
    SourceRole.CRITICISM: ClaimKind.INTERPRETATION,
    SourceRole.PROMOTION: ClaimKind.VENDOR_CLAIM,
}


def digest(value: str) -> None:
    if type(value) is not str or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("invalid_history_digest")


@dataclass(frozen=True)
class EntityRef:
    """Bind the spelling and entity reviewed with a claim to an exact graph node."""

    id: str
    node_digest: str

    def __post_init__(self) -> None:
        identifier(self.id)
        digest(self.node_digest)

    @classmethod
    def from_node(cls, node: Node) -> "EntityRef":
        return cls(node.id, node.claim().key.revision)


class DateRole(StrEnum):
    CREATION = "creation"
    SCREENING = "screening"
    EXHIBITION = "exhibition"
    PERFORMANCE = "performance"
    PUBLICATION = "publication"
    ARCHIVAL_CAPTURE = "archival_capture"


@dataclass(frozen=True)
class HistoricalDate:
    """Reports about the same named occurrence share a slot even if dates disagree."""

    slot: str
    role: DateRole
    during: DateSpan
    kind: str = field(default="date", init=False)

    def __post_init__(self) -> None:
        identifier(self.slot)
        if type(self.role) is not DateRole or type(self.during) is not DateSpan:
            raise ValueError("invalid_history_date")


class InfluenceBasis(StrEnum):
    DOCUMENTED_ENCOUNTER = "documented_encounter"
    ARTIST_ACKNOWLEDGEMENT = "artist_acknowledgement"
    INTERPRETIVE_PROPOSAL = "interpretive_proposal"
    FORMAL_RESEMBLANCE = "formal_resemblance"


@dataclass(frozen=True)
class Influence:
    precursor: EntityRef
    basis: InfluenceBasis
    kind: str = field(default="influence", init=False)

    def __post_init__(self) -> None:
        if type(self.precursor) is not EntityRef or type(self.basis) is not InfluenceBasis:
            raise ValueError("invalid_history_influence")


class Axis(StrEnum):
    FORM = "form"
    LABOR = "labor"
    AUDIENCE = "audience"
    TECHNOLOGY = "technology"
    INSTITUTIONS = "institutions"
    HISTORICAL_CONTEXT = "historical_context"


@dataclass(frozen=True)
class Reading:
    axis: Axis
    summary: str
    kind: str = field(default="reading", init=False)

    def __post_init__(self) -> None:
        if type(self.axis) is not Axis:
            raise ValueError("invalid_history_axis")
        text(self.summary, limit=768)


@dataclass(frozen=True)
class Context:
    region: str
    local_context: EntityRef
    axis: Axis
    kind: str = field(default="context", init=False)

    def __post_init__(self) -> None:
        text(self.region, limit=128)
        if type(self.local_context) is not EntityRef or type(self.axis) is not Axis:
            raise ValueError("invalid_history_context")


class TermUse(StrEnum):
    CONTEMPORARY = "contemporary"
    RETROSPECTIVE = "retrospective"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Terminology:
    term: str
    locale: str
    use: TermUse
    event: DateSpan
    attested_from: date | None
    kind: str = field(default="terminology", init=False)

    def __post_init__(self) -> None:
        text(self.term, limit=160)
        language(self.locale)
        day(self.attested_from)
        if type(self.use) is not TermUse or type(self.event) is not DateSpan:
            raise ValueError("invalid_history_terminology")
        if self.use is TermUse.CONTEMPORARY and (
            self.attested_from is None or self.event.start is None or self.event.approximate
            or self.event.start < self.attested_from
        ):
            raise ValueError("contemporary_term_not_attested")


class TranslationStatus(StrEnum):
    CONTESTED = "contested"
    CONTEXT_DEPENDENT = "context_dependent"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True)
class TranslationNote:
    original_locale: str
    reading_locale: str
    status: TranslationStatus
    note: str
    kind: str = field(default="translation_note", init=False)

    def __post_init__(self) -> None:
        language(self.original_locale)
        language(self.reading_locale)
        if self.original_locale.casefold() == self.reading_locale.casefold() or type(self.status) is not TranslationStatus:
            raise ValueError("invalid_history_translation")
        text(self.note, limit=512)


class CreditRole(StrEnum):
    CREATOR = "creator"
    PERFORMER = "performer"
    COLLABORATOR = "collaborator"


class CreditStatus(StrEnum):
    DOCUMENTED = "documented"
    PROVISIONAL = "provisional"
    DISPUTED = "disputed"


@dataclass(frozen=True)
class Credit:
    contributor: EntityRef
    role: CreditRole
    status: CreditStatus
    kind: str = field(default="credit", init=False)

    def __post_init__(self) -> None:
        if (type(self.contributor) is not EntityRef or type(self.role) is not CreditRole
                or type(self.status) is not CreditStatus):
            raise ValueError("invalid_history_credit")


@dataclass(frozen=True)
class Promotion:
    summary: str
    kind: str = field(default="promotion", init=False)

    def __post_init__(self) -> None:
        text(self.summary, limit=512)


type Observation = HistoricalDate | Influence | Reading | Context | Terminology | TranslationNote | Credit | Promotion

OBSERVATION_ROLES: dict[type[Observation], frozenset[SourceRole]] = {
    HistoricalDate: _DOCUMENTARY_ROLES,
    Influence: _DOCUMENTARY_ROLES | _READING_ROLES,
    Reading: _READING_ROLES,
    Context: _DOCUMENTARY_ROLES | _READING_ROLES,
    Terminology: _DOCUMENTARY_ROLES | _READING_ROLES,
    TranslationNote: _READING_ROLES,
    Credit: _DOCUMENTARY_ROLES,
    Promotion: frozenset({SourceRole.PROMOTION}),
}
INFLUENCE_ROLES = {
    InfluenceBasis.DOCUMENTED_ENCOUNTER: frozenset({SourceRole.PRIMARY}),
    InfluenceBasis.ARTIST_ACKNOWLEDGEMENT: frozenset({SourceRole.TESTIMONY}),
    InfluenceBasis.INTERPRETIVE_PROPOSAL: _READING_ROLES,
    InfluenceBasis.FORMAL_RESEMBLANCE: _READING_ROLES,
}


@dataclass(frozen=True, kw_only=True)
class ResearchAssertion:
    id: str
    revision: str
    subject: EntityRef
    topic: Topic
    source_role: SourceRole
    source: RevisionKey
    evidence_id: str
    observation: Observation
    attributed_to: EntityRef | None = None
    previous: str | None = None
    schema_version: ClassVar[int] = 1

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.revision)
        if self.previous is not None:
            identifier(self.previous)
            if self.revision == self.previous:
                raise ValueError("invalid_history_revision_chain")
        digest(self.evidence_id)
        if (type(self.subject) is not EntityRef or type(self.topic) is not Topic
                or type(self.source_role) is not SourceRole or type(self.source) is not RevisionKey
                or self.source_role not in OBSERVATION_ROLES.get(type(self.observation), frozenset())):
            raise ValueError("invalid_history_source_role")
        if self.attributed_to is None:
            if self.source_role is not SourceRole.PRIMARY:
                raise ValueError("history_attribution_required")
        elif type(self.attributed_to) is not EntityRef:
            raise ValueError("invalid_history_attribution")
        observation = self.observation
        if isinstance(observation, Influence):
            if (self.subject.id == observation.precursor.id or self.source_role not in INFLUENCE_ROLES[observation.basis]
                    or observation.basis is InfluenceBasis.ARTIST_ACKNOWLEDGEMENT and self.subject != self.attributed_to):
                raise ValueError("invalid_history_influence_attribution")
        if (isinstance(observation, Credit) and observation.status is CreditStatus.DOCUMENTED
                and self.source_role is not SourceRole.PRIMARY):
            raise ValueError("documented_credit_requires_primary_source")
        if (isinstance(observation, Terminology) and observation.use is TermUse.CONTEMPORARY
                and self.source_role is not SourceRole.PRIMARY):
            raise ValueError("contemporary_term_requires_primary_source")

    def candidate(self) -> dict[str, Any]:
        return {"schema_version": self.schema_version, **asdict(self)}

    def claim(self, *, supersedes: str | None = None) -> ClaimRevision:
        revision = stable_id("av-history-statement-v1", canonical(self.candidate()))
        return ClaimRevision(RevisionKey("av-history", self.id, revision), f"History assertion {self.id}/{self.revision}",
                             CLASSIFICATION[self.source_role], ClaimScope.HISTORY, limitations=revision, supersedes=supersedes)

    def references(self) -> tuple[EntityRef, ...]:
        refs = [self.subject]
        if self.attributed_to is not None:
            refs.append(self.attributed_to)
        match self.observation:
            case Influence(precursor=precursor):
                refs.append(precursor)
            case Context(local_context=context):
                refs.append(context)
            case Credit(contributor=contributor):
                refs.append(contributor)
        return tuple(refs)
