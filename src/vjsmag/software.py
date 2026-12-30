"""Exact-release software knowledge backed by the local evidence journal."""

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import date
from enum import StrEnum
import json
import re
from unicodedata import normalize
from urllib.parse import urlsplit

from .decision_journal import Citation, DecisionJournal
from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, RevisionKey, SourceKind, text

_VERSION = re.compile(
    r"(0|[1-9][0-9]*)(?:\.(0|[1-9][0-9]*))?(?:\.(0|[1-9][0-9]*))?"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
)


def version_order(value: str) -> tuple[tuple[int, ...], bool, tuple[tuple[int, int | str], ...]]:
    """Order SemVer and shortened numeric releases. Build metadata affects identity only."""
    match = _VERSION.fullmatch(value) if type(value) is str and len(value) <= 96 else None
    if not match:
        raise ValueError("unsupported_version_order")
    major, minor, patch, prerelease, _build = match.groups()
    parts = prerelease.split(".") if prerelease else []
    if any(part.isdecimal() and len(part) > 1 and part.startswith("0") for part in parts):
        raise ValueError("unsupported_version_order")
    return (
        (int(major), int(minor or 0), int(patch or 0)), not parts,
        tuple((0, int(part)) if part.isdecimal() else (1, part) for part in parts),
    )


def identifier(value: str) -> None:
    if type(value) is not str or not re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", value) or len(value) > 80:
        raise ValueError("invalid_catalog_identifier")


def day(value: date | None) -> None:
    if value is not None and type(value) is not date:
        raise ValueError("invalid_catalog_date")


def public_url(value: str) -> str:
    text(value, limit=1024)
    url = urlsplit(value)
    if (
        any(character.isspace() or ord(character) < 32 for character in value) or "\\" in value
        or url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None
        or url.port is not None or url.query or not re.fullmatch(r"[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", url.hostname)
    ):
        raise ValueError("invalid_documentation_url")
    return value


def _unique[T](records: Iterable[T]) -> tuple[T, ...]:
    items = tuple(records)
    if len(set(items)) != len(items):
        raise ValueError("duplicate_catalog_value")
    return items


def _name(value: str) -> str:
    return normalize("NFKC", value).casefold().strip()


@dataclass(frozen=True)
class Label:
    spelling: str
    language: str
    since: date | None = None
    until: date | None = None

    def __post_init__(self) -> None:
        text(self.spelling, limit=128)
        if not re.fullmatch(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*", self.language):
            raise ValueError("invalid_label_language")
        day(self.since)
        day(self.until)
        if self.since and self.until and self.since >= self.until:
            raise ValueError("invalid_label_period")

    def matches(self, spelling: str, language: str, on: date) -> bool:
        return (
            _name(self.spelling) == _name(spelling) and self.language.casefold() == language.casefold()
            and (self.since is None or self.since <= on) and (self.until is None or on < self.until)
        )


@dataclass(frozen=True, order=True)
class ReleaseKey:
    product: str
    edition: str
    version: str

    def __post_init__(self) -> None:
        identifier(self.product)
        identifier(self.edition)
        # Exact vendor spellings include Unity-style builds and specification snapshots.
        if type(self.version) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,95}", self.version):
            raise ValueError("invalid_release_label")


@dataclass(frozen=True)
class Edition:
    id: str
    labels: tuple[Label, ...]

    def __post_init__(self) -> None:
        identifier(self.id)
        if not _unique(self.labels):
            raise ValueError("edition_label_required")


@dataclass(frozen=True)
class Product:
    id: str
    labels: tuple[Label, ...]
    editions: tuple[Edition, ...]
    official_site: str | None

    def __post_init__(self) -> None:
        identifier(self.id)
        if not _unique(self.labels):
            raise ValueError("product_label_required")
        if not self.editions or len({edition.id for edition in self.editions}) != len(self.editions):
            raise ValueError("invalid_product_editions")
        if self.official_site is not None:
            public_url(self.official_site)


class Deployment(StrEnum):
    STANDALONE = "standalone"
    PLUGIN = "plugin"
    LIBRARY = "library"
    BROWSER = "browser"
    SPECIFICATION = "specification"


@dataclass(frozen=True)
class Environment:
    os: str
    os_version: str
    architecture: str
    deployment: Deployment
    host: str | None = None
    host_version: str | None = None
    hardware: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for value in (self.os, self.os_version, self.architecture):
            text(value, limit=128)
            if _name(value) in {"any", "unknown", "unspecified", "*"}:
                raise ValueError("exact_environment_required")
        if type(self.deployment) is not Deployment:
            raise ValueError("invalid_deployment")
        if self.deployment in {Deployment.PLUGIN, Deployment.BROWSER, Deployment.LIBRARY}:
            for host_field in (self.host, self.host_version):
                if host_field is None or _name(host_field) in {"any", "unknown", "unspecified", "*"}:
                    raise ValueError("versioned_host_required")
                text(host_field, limit=128)
        elif self.host is not None or self.host_version is not None:
            raise ValueError("unexpected_host")
        for value in self.hardware:
            text(value, limit=128)
        object.__setattr__(self, "hardware", tuple(sorted(_unique(self.hardware))))


@dataclass(frozen=True)
class Release:
    key: ReleaseKey
    released_on: date | None
    documentation: tuple[str, ...] = ()
    release_notes: str | None = None
    learning_resources: tuple[str, ...] = ()
    related_stories: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        day(self.released_on)
        for link in (*_unique(self.documentation), *_unique(self.learning_resources)):
            public_url(link)
        if self.release_notes is not None:
            public_url(self.release_notes)
        for story in _unique(self.related_stories):
            identifier(story)


class Facet(StrEnum):
    OS = "os_compatibility"
    HARDWARE = "hardware_requirements"
    PROTOCOL = "protocol"
    INPUT_FORMAT = "input_format"
    OUTPUT_FORMAT = "output_format"
    LICENSE = "license"
    PRICE = "price"
    DEPENDENCY = "dependency"
    WORKFLOW = "workflow"
    LIMITATION = "limitation"
    CAPABILITY = "capability"


class Basis(StrEnum):
    OFFICIAL = "official_documentation"
    REPORTED = "reported_behavior"
    TESTED = "independently_executed"


_SOURCE_KINDS = {
    Basis.OFFICIAL: frozenset({SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.MANUFACTURER}),
    Basis.REPORTED: frozenset({SourceKind.COMMUNITY, SourceKind.SPECIALIST, SourceKind.INTERVIEW}),
    Basis.TESTED: frozenset({SourceKind.REPRODUCED_TEST}),
}
_PRIMARY_KINDS = _SOURCE_KINDS[Basis.OFFICIAL] | _SOURCE_KINDS[Basis.TESTED]

_CLAIM_KINDS = {
    Basis.OFFICIAL: ClaimKind.VENDOR_CLAIM, Basis.REPORTED: ClaimKind.COMMUNITY_REPORT, Basis.TESTED: ClaimKind.FACT,
}


@dataclass(frozen=True)
class Question:
    release: ReleaseKey
    environment: Environment
    facet: Facet
    topic: str

    def __post_init__(self) -> None:
        if type(self.facet) is not Facet:
            raise ValueError("invalid_software_facet")
        identifier(self.topic)


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_date_json)


def _date_json(value: object) -> str:
    if type(value) is date:
        return value.isoformat()
    raise TypeError("invalid_catalog_value")


@dataclass(frozen=True)
class Fact:
    statement: str
    scope: Question
    basis: Basis
    supported: bool
    value: str
    observed_on: date
    review_by: date

    def __post_init__(self) -> None:
        identifier(self.statement)
        if type(self.basis) is not Basis or type(self.supported) is not bool:
            raise ValueError("invalid_software_statement")
        text(self.value, limit=512)
        if type(self.observed_on) is not date or type(self.review_by) is not date or self.observed_on >= self.review_by:
            raise ValueError("invalid_review_window")

    def claim(self, *, supersedes: str | None = None) -> ClaimRevision:
        scope = _canonical(asdict(self.scope))
        revision = stable_id("software-statement-v1", _canonical(asdict(self)))
        key = RevisionKey("software", stable_id(scope, self.basis, self.statement), revision)
        # This binds review to the entire typed assertion, including its scope and review window.
        release = self.scope.release
        binding = f"{release.product}/{release.edition}/{release.version} {self.scope.facet}/{self.scope.topic}"
        return ClaimRevision(key, self.value, _CLAIM_KINDS[self.basis], ClaimScope.TECHNICAL,
                             release.version, limitations=f"{binding} {stable_id(scope)}", supersedes=supersedes)


class AnswerStatus(StrEnum):
    DOCUMENTED = "documented"
    TESTED = "independently_tested"
    REPORTED = "reported_only"
    CONFLICT = "conflicting_evidence"
    UNKNOWN = "insufficient_evidence"


@dataclass(frozen=True)
class Observation:
    fact: Fact
    citations: tuple[Citation, ...]
    contradictions: tuple[Citation, ...] = ()


@dataclass(frozen=True)
class Answer:
    scope: Question
    status: AnswerStatus
    reason: str
    supported: bool | None = None
    observations: tuple[Observation, ...] = ()
    dependency: str | None = None
    receipts: tuple[str, ...] = field(default=(), compare=False)


@dataclass(frozen=True)
class ReleaseChange:
    facet: Facet
    topic: str
    kind: str


class Catalog:
    def __init__(self, products: Iterable[Product], releases: Iterable[Release], facts: Iterable[Fact]) -> None:
        product_records, release_records = tuple(products), tuple(releases)
        self._products = {product.id: product for product in product_records}
        self._releases = {release.key: release for release in release_records}
        self._facts: dict[Question, list[Fact]] = {}
        if len(product_records) != len(self._products) or len(release_records) != len(self._releases):
            raise ValueError("duplicate_catalog_key")
        editions = {(product.id, edition.id) for product in self._products.values() for edition in product.editions}
        if any((key.product, key.edition) not in editions for key in self._releases):
            raise ValueError("unknown_release_edition")
        keys = set()
        for fact in facts:
            key = fact.claim().key.series
            release = self._releases.get(fact.scope.release)
            if key in keys or release is None:
                raise ValueError("duplicate_or_unbound_statement")
            if release.released_on and fact.observed_on < release.released_on:
                raise ValueError("statement_predates_release")
            keys.add(key)
            self._facts.setdefault(fact.scope, []).append(fact)

    def products_named(self, spelling: str, language: str, *, on: date) -> tuple[Product, ...]:
        return tuple(sorted(
            (product for product in self._products.values()
             if any(label.matches(spelling, language, on) for label in product.labels)),
            key=lambda product: product.id,
        ))

    def edition_for(self, product_id: str, spelling: str, language: str, version: str) -> ReleaseKey | None:
        product = self._products.get(product_id)
        if product is None:
            return None
        found = []
        for edition in product.editions:
            key = ReleaseKey(product_id, edition.id, version)
            release = self._releases.get(key)
            if release and release.released_on and any(
                label.matches(spelling, language, release.released_on) for label in edition.labels
            ):
                found.append(key)
        return found[0] if len(found) == 1 else None

    def facts_for(self, scope: Question) -> tuple[Fact, ...]:
        """Return candidates for a trusted operator to review separately."""
        return tuple(self._facts.get(scope, ()))

    def answer(self, scope: Question, *, on: date, journal: DecisionJournal | None = None) -> Answer:
        if type(on) is not date:
            raise ValueError("query_date_required")
        release = self._releases.get(scope.release)
        if not release or release.released_on and release.released_on > on:
            return Answer(scope, AnswerStatus.UNKNOWN, "exact_release_unavailable")
        candidates = self.facts_for(scope)
        active = sorted((fact for fact in candidates if fact.observed_on <= on < fact.review_by),
                        key=lambda fact: (fact.basis, fact.statement))
        if not active:
            reason = "review_window_unavailable" if candidates else "exact_environment_or_topic_unrecorded"
            return Answer(scope, AnswerStatus.UNKNOWN, reason)
        if journal is None:
            return Answer(scope, AnswerStatus.UNKNOWN, "review_journal_required")
        return _assess(scope, active, journal)

    def release_answers(
        self, product: str, edition: str, environment: Environment, facet: Facet, topic: str, *,
        on: date, journal: DecisionJournal | None = None,
    ) -> tuple[Answer, ...]:
        """Evaluate this question separately for every listed release of the edition."""
        releases = (value for value in self._releases.values() if (value.key.product, value.key.edition) == (product, edition))
        ordered = sorted(releases, key=lambda value: (value.released_on or date.max, value.key.version))
        return tuple(self.answer(Question(value.key, environment, facet, topic), on=on, journal=journal)
                     for value in ordered)

    def diff(self, old: ReleaseKey, new: ReleaseKey, environment: Environment) -> tuple[ReleaseChange, ...]:
        """Compare candidate statements. A missing statement means unrecorded in the new release."""
        if (old.product, old.edition) != (new.product, new.edition) or old == new:
            raise ValueError("compare_distinct_releases_of_same_edition")
        if old not in self._releases or new not in self._releases:
            raise ValueError("unknown_release")
        before = self._inventory(old, environment)
        after = self._inventory(new, environment)
        changes = []
        for facet, topic in sorted(before.keys() | after.keys()):
            previous, current = before.get((facet, topic)), after.get((facet, topic))
            if previous != current:
                kind = "added" if previous is None else "unrecorded" if current is None else "changed"
                changes.append(ReleaseChange(facet, topic, kind))
        return tuple(changes)

    def _inventory(
        self, release: ReleaseKey, environment: Environment,
    ) -> dict[tuple[Facet, str], set[tuple[Basis, bool, str]]]:
        return {
            (scope.facet, scope.topic): {(fact.basis, fact.supported, fact.value) for fact in facts}
            for scope, facts in self._facts.items() if scope.release == release and scope.environment == environment
        }

    def is_current(self, answer: Answer, *, on: date, journal: DecisionJournal,
                   scope: Question | None = None) -> bool:
        target = answer.scope if scope is None else scope
        return (
            answer.dependency is not None and target == answer.scope
            and self.answer(target, on=on, journal=journal).dependency == answer.dependency
        )


def _assess(scope: Question, active: list[Fact], journal: DecisionJournal) -> Answer:
    observations = []
    receipts = []
    stamps = []
    blocked = False
    claims = tuple(fact.claim() for fact in active)
    for fact, claim, (decision, citations) in zip(active, claims, journal.assess_exact_claims(claims), strict=True):
        assessment = decision.assessment
        positive = tuple(citation for citation in citations
                         if citation.evidence_id in assessment.support and citation.authority in _SOURCE_KINDS[fact.basis])
        negative = tuple(citation for citation in citations if citation.evidence_id in assessment.contradictions)
        if assessment.status in {"conflict", "contradicted"} and (
            positive or any(citation.authority in _PRIMARY_KINDS for citation in negative)
        ):
            observations.append(Observation(fact, positive, negative))
            blocked |= fact.basis is not Basis.REPORTED
        elif assessment.status == "supported" and positive:
            observations.append(Observation(fact, positive))
            receipts.append(decision.id)
            stamps.append((claim.key.id, assessment.reviews, tuple(citation.evidence_id for citation in positive)))
    primary = [item.fact for item in observations if item.fact.basis is not Basis.REPORTED]
    assertions = {(fact.supported, fact.value) for fact in primary}
    if blocked or len(assertions) > 1:
        return Answer(scope, AnswerStatus.CONFLICT, "conflicting_reviewed_statements", observations=tuple(observations))
    if not primary:
        if observations:
            return Answer(scope, AnswerStatus.REPORTED, "primary_documentation_or_test_required",
                          observations=tuple(observations))
        return Answer(scope, AnswerStatus.UNKNOWN, "primary_documentation_or_test_required")
    tested = any(fact.basis is Basis.TESTED for fact in primary)
    return Answer(scope, AnswerStatus.TESTED if tested else AnswerStatus.DOCUMENTED, "exact_reviewed_scope",
                  primary[0].supported, tuple(observations),
                  stable_id("software-answer-v1", _canonical(stamps)), tuple(receipts))
