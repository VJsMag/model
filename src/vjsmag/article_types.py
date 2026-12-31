"""Immutable inputs and editorial review states for private article production."""

from dataclasses import asdict, dataclass
from enum import StrEnum

from .culture_types import canonical, identifier, language
from .evidence import stable_id
from .fact_claims import Annotation, Facet, Proposition, Quote, Span
from .lineage import RevisionKey, text


class Workflow(StrEnum):
    GUIDE = "technical_guide"
    PROFILE = "reported_profile"
    INTERVIEW = "artist_interview"
    FESTIVAL = "festival_review"
    CRITICISM = "audiovisual_criticism"
    PRODUCT = "product_analysis"


class Section(StrEnum):
    SCOPE = "scope"
    PROCEDURE = "procedure"
    VERIFICATION = "verification"
    CONTEXT = "context"
    WORK = "work"
    SOURCING = "sourcing"
    TESTIMONY = "testimony"
    ATTRIBUTION = "attribution"
    EDITION = "edition"
    OBSERVATIONS = "observations"
    ASSESSMENT = "assessment"
    READING = "reading"
    ALTERNATIVES = "alternatives"
    TEST_SETUP = "test_setup"
    RESULTS = "results"
    DISCLOSURES = "disclosures"
    OTHER = "other"


class Role(StrEnum):
    AUTHOR = "author"
    RESEARCHER = "researcher"
    EDITOR = "editor"
    FACT_CHECKER = "fact_checker"
    COPY_EDITOR = "copy_editor"
    RIGHTS_REVIEWER = "rights_reviewer"
    TRANSLATION_REVIEWER = "translation_reviewer"
    TECHNICAL_REVIEWER = "technical_reviewer"
    INTERVIEWER = "interviewer"
    CRITIC = "critic"


@dataclass(frozen=True)
class Recipe:
    sections: tuple[Section, ...]
    specialist: Role
    rubric: str


RECIPES = {
    Workflow.GUIDE: Recipe((Section.SCOPE, Section.PROCEDURE, Section.VERIFICATION), Role.TECHNICAL_REVIEWER,
                          "Name the exact versions, prerequisites, observable results and recovery conditions."),
    Workflow.PROFILE: Recipe((Section.CONTEXT, Section.WORK, Section.SOURCING), Role.RESEARCHER,
                            "Preserve the practitioner's credits, regional context and evidence of their work."),
    Workflow.INTERVIEW: Recipe((Section.CONTEXT, Section.TESTIMONY, Section.ATTRIBUTION), Role.INTERVIEWER,
                              "Keep the exact speaker, question context, original wording and translation provenance."),
    Workflow.FESTIVAL: Recipe((Section.EDITION, Section.OBSERVATIONS, Section.ASSESSMENT), Role.CRITIC,
                             "Distinguish the published programme, observed performances and attributed appraisal."),
    Workflow.CRITICISM: Recipe((Section.WORK, Section.READING, Section.ALTERNATIVES), Role.CRITIC,
                              "Anchor interpretations in the work and give competing readings a fair account."),
    Workflow.PRODUCT: Recipe((Section.TEST_SETUP, Section.RESULTS, Section.DISCLOSURES), Role.TECHNICAL_REVIEWER,
                            "Distinguish vendor documentation, measured behavior, limits and commercial involvement."),
}


class Stage(StrEnum):
    PITCH = "pitch"
    RESEARCH = "research"
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    BLOCKED = "blocked"
    CHANGES_REQUESTED = "changes_requested"
    APPROVED = "approved_for_private_review"
    INVALIDATED = "approval_invalidated"
    HISTORICAL = "historical_revision"


class Vote(StrEnum):
    ACCEPT = "accept"
    REJECT = "reject"


class Lane(StrEnum):
    FACT = "fact"
    RIGHTS = "rights"
    COPY = "copy"
    TRANSLATION = "translation"
    SPECIALIST = "specialist"


LANE_ROLE = {Lane.FACT: Role.FACT_CHECKER, Lane.RIGHTS: Role.RIGHTS_REVIEWER,
             Lane.COPY: Role.COPY_EDITOR, Lane.TRANSLATION: Role.TRANSLATION_REVIEWER}


class PassageKind(StrEnum):
    PROSE = "candidate_prose"
    QUOTE = "quotation"
    CAPTION = "caption"


def digest(value: str) -> None:
    if type(value) is not str or len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError("invalid_article_digest")


def _ids(values: tuple[str, ...], *, limit: int = 64) -> None:
    if type(values) is not tuple or not 1 <= len(values) <= limit:
        raise ValueError("invalid_article_references")
    for value in values:
        identifier(value)
    if len(set(values)) != len(values):
        raise ValueError("duplicate_article_reference")


@dataclass(frozen=True)
class Operator:
    roles: frozenset[Role]
    display_name: str | None = None

    def __post_init__(self) -> None:
        if type(self.roles) is not frozenset or not self.roles or any(type(role) is not Role for role in self.roles):
            raise ValueError("invalid_article_operator")
        if self.display_name is not None:
            text(self.display_name, limit=160)
        if Role.AUTHOR in self.roles and self.display_name is None:
            raise ValueError("trusted_author_name_required")


@dataclass(frozen=True)
class Pitch:
    article: str
    workflow: Workflow
    title: str
    purpose: str
    proposal_digest: str | None = None

    def __post_init__(self) -> None:
        identifier(self.article)
        if type(self.workflow) is not Workflow:
            raise ValueError("invalid_article_workflow")
        text(self.title, limit=256)
        text(self.purpose, limit=768)
        if self.proposal_digest is not None:
            digest(self.proposal_digest)


@dataclass(frozen=True)
class TextClaim:
    span: Span
    proposition: Proposition

    def __post_init__(self) -> None:
        if type(self.span) is not Span or type(self.proposition) is not Proposition:
            raise ValueError("invalid_article_claim")


@dataclass(frozen=True)
class ProtectedTerm:
    original: str
    rendering: str
    keep_original: bool = True

    def __post_init__(self) -> None:
        text(self.original, limit=128)
        text(self.rendering, limit=128)
        if type(self.keep_original) is not bool or self.keep_original and self.original != self.rendering:
            raise ValueError("protected_article_spelling_must_be_preserved")


@dataclass(frozen=True)
class TranslationNote:
    original_locale: str
    target_locale: str
    translator: str
    note: str
    protected: tuple[ProtectedTerm, ...]

    def __post_init__(self) -> None:
        language(self.original_locale)
        language(self.target_locale)
        identifier(self.translator)
        text(self.note, limit=512)
        if (self.original_locale.casefold() == self.target_locale.casefold() or type(self.protected) is not tuple
                or len(self.protected) > 32 or any(type(item) is not ProtectedTerm for item in self.protected)
                or len({item.original for item in self.protected}) != len(self.protected)):
            raise ValueError("invalid_article_translation")


@dataclass(frozen=True)
class ImageRequirement:
    component: RevisionKey
    source: RevisionKey
    credit: str
    alt_text: str
    requirement: str

    def __post_init__(self) -> None:
        if type(self.component) is not RevisionKey or type(self.source) is not RevisionKey:
            raise ValueError("invalid_article_image_binding")
        text(self.credit, limit=256)
        text(self.alt_text, limit=384)
        text(self.requirement, limit=512)


@dataclass(frozen=True)
class Passage:
    id: str
    kind: PassageKind
    candidate: str
    annotations: tuple[str, ...]
    claims: tuple[TextClaim, ...]
    translation: TranslationNote | None = None
    image: ImageRequirement | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        text(self.candidate, limit=4096)
        _ids(self.annotations, limit=24)
        if (type(self.kind) is not PassageKind or type(self.claims) is not tuple or len(self.claims) > 24
                or any(type(item) is not TextClaim for item in self.claims)
                or len({item.span for item in self.claims}) != len(self.claims)):
            raise ValueError("invalid_article_passage")
        for item in self.claims:
            item.span.get(self.candidate)
        if self.translation is not None and type(self.translation) is not TranslationNote:
            raise ValueError("invalid_article_translation")
        if (self.kind is PassageKind.CAPTION) != (type(self.image) is ImageRequirement):
            raise ValueError("article_caption_requires_image")
        if self.image is not None and type(self.image) is not ImageRequirement:
            raise ValueError("invalid_article_image")
        if self.kind is PassageKind.QUOTE and (len(self.claims) != 1 or not isinstance(self.claims[0].proposition.value, Quote)):
            raise ValueError("article_quotation_requires_one_attribution")
        if self.kind is not PassageKind.QUOTE and any(item.proposition.facet is Facet.QUOTE for item in self.claims):
            raise ValueError("article_quotation_requires_separate_passage")


@dataclass(frozen=True)
class OutlineEntry:
    section: Section
    heading: str
    intent: str
    passages: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.section) is not Section:
            raise ValueError("invalid_article_section")
        text(self.heading, limit=160)
        text(self.intent, limit=384)
        _ids(self.passages)


@dataclass(frozen=True)
class SeoSuggestion:
    title: str
    description: str
    terms: tuple[str, ...]

    def __post_init__(self) -> None:
        text(self.title, limit=160)
        text(self.description, limit=320)
        if type(self.terms) is not tuple or len(self.terms) > 12:
            raise ValueError("invalid_article_seo_terms")
        for term in self.terms:
            text(term, limit=96)


@dataclass(frozen=True)
class OpenDecision:
    id: str
    question: str
    passage: str | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        text(self.question, limit=512)
        if self.passage is not None:
            identifier(self.passage)


@dataclass(frozen=True)
class DraftPackage:
    article: str
    revision: str
    workflow: Workflow
    title: str
    locale: str
    outline: tuple[OutlineEntry, ...]
    passages: tuple[Passage, ...]
    annotations: tuple[Annotation, ...]
    seo: SeoSuggestion
    disclosures: tuple[str, ...]
    unresolved: tuple[OpenDecision, ...]
    previous: str | None = None

    def __post_init__(self) -> None:
        identifier(self.article)
        identifier(self.revision)
        text(self.title, limit=256)
        language(self.locale)
        if self.previous is not None:
            digest(self.previous)
        if type(self.workflow) is not Workflow or type(self.seo) is not SeoSuggestion:
            raise ValueError("invalid_article_package")
        for group, kind, low, high in (
            (self.outline, OutlineEntry, 1, 16), (self.passages, Passage, 1, 32),
            (self.annotations, Annotation, 1, 64), (self.unresolved, OpenDecision, 0, 32),
        ):
            if type(group) is not tuple or not low <= len(group) <= high or any(type(item) is not kind for item in group):
                raise ValueError("invalid_article_package_rows")
        required = RECIPES[self.workflow].sections
        if tuple(item.section for item in self.outline if item.section in required) != required:
            raise ValueError("article_outline_missing_workflow_sections")
        ids = tuple(item.id for item in self.passages)
        _ids(ids)
        _ids(tuple(item.id for item in self.annotations))
        placement = tuple(key for section in self.outline for key in section.passages)
        if len(placement) != len(ids) or set(placement) != set(ids):
            raise ValueError("article_passages_need_one_outline_anchor")
        if {key for passage in self.passages for key in passage.annotations} != {item.id for item in self.annotations}:
            raise ValueError("article_annotations_require_exact_passage_references")
        if len({item.id for item in self.unresolved}) != len(self.unresolved) or any(
            item.passage is not None and item.passage not in ids for item in self.unresolved
        ):
            raise ValueError("invalid_article_decision_references")
        if type(self.disclosures) is not tuple or len(self.disclosures) > 12:
            raise ValueError("invalid_article_disclosures")
        for item in self.disclosures:
            text(item, limit=512)
        if self.workflow is Workflow.PRODUCT and not self.disclosures:
            raise ValueError("product_analysis_requires_disclosure")
        if self.workflow is Workflow.INTERVIEW:
            testimony = next(entry for entry in self.outline if entry.section is Section.TESTIMONY)
            if not any(item.id in testimony.passages and item.kind is PassageKind.QUOTE for item in self.passages):
                raise ValueError("interview_requires_attributed_testimony")

    @property
    def digest(self) -> str:
        return stable_id("private-article-revision-v1", canonical(asdict(self)))


def required_lanes(passage: Passage) -> tuple[Lane, ...]:
    base = (Lane.FACT, Lane.RIGHTS, Lane.COPY, Lane.SPECIALIST)
    return (*base, Lane.TRANSLATION) if passage.translation else base
