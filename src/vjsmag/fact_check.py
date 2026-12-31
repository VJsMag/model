"""Private, source-grounded editorial reports for extracted assertions."""

from collections.abc import Iterable, Mapping
from datetime import date
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import islice
import re

from .decision_journal import AuthorizedCitation, AuthorizedClaim, Citation, DecisionJournal
from .fact_claims import (
    AUTHORITY, TECHNICAL, Annotation, Appearance, Basis, CodecMode, Context, Credit, DateReport, DateRole, Diagnosis, Facet,
    Measurement, Proposition, ProtocolMode, Quantity, Quote, Release, ReleaseState, Span, Unit, Value, complete_scope,
)
from .fact_extract import Candidate, DraftText, extract_claims, numeric_literals
from .lineage import RevisionKey
from .rights import RightsRequest, RightsScope, Use

MAX_ANNOTATIONS = 1024


class Status(StrEnum):
    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    VERSION_LIMITED = "version_limited"
    INTERPRETATION = "interpretation"
    INSUFFICIENT = "insufficient_evidence"


class Comparison(StrEnum):
    MATCH = "exact_scope_match"
    CONTRADICTION = "exact_scope_disagreement"
    VERSION_LIMIT = "different_version_or_revision"
    CONTEXT = "different_subject_edition_venue_or_setup"
    BASIS = "different_source_basis"
    FIELD = "different_profile_role_or_utterance"
    UNIT = "incompatible_unit_dimensions"
    INCOMPLETE = "missing_exact_claim_scope"
    PASSAGE = "exact_passage_does_not_match_annotation"
    AUTHORITY = "source_authority_mismatch"
    DISPUTED = "annotation_review_disputed"


@dataclass(frozen=True)
class Assertion:
    candidate_id: str
    proposition: Proposition

    def __post_init__(self) -> None:
        if (type(self.candidate_id) is not str or not re.fullmatch(r"[a-f0-9]{64}", self.candidate_id)
                or type(self.proposition) is not Proposition):
            raise ValueError("invalid_fact_assertion")


@dataclass(frozen=True)
class CitedPassage:
    citation: Citation
    annotation_id: str
    excerpt_span: Span
    observed_basis: Basis
    comparison: Comparison
    observed_context: Context
    observed_value: Value | None
    original_locale: str | None
    original_excerpt: str | None
    translated_excerpt: str | None = None
    translation_locale: str | None = None
    translator: str | None = None


@dataclass(frozen=True)
class Finding:
    candidate: Candidate
    status: Status
    evidence: tuple[CitedPassage, ...]
    discrepancy: str
    suggested_verification: str
    unresolved_questions: tuple[str, ...]


@dataclass(frozen=True)
class ReviewReport:
    draft_id: str
    revision: str
    draft_digest: str
    findings: tuple[Finding, ...]
    stale_assertions: tuple[str, ...]
    status: str = field(default="editorial_review_required", init=False)


_VERIFY = {
    Facet.SOFTWARE_VERSION: "Check the dated release note for the exact build and edition, including release stage.",
    Facet.CODEC: "Confirm the same codec profile, container, direction, bit depth, operating system and application build.",
    Facet.HARDWARE: "Check the specification table or independent test for the exact hardware revision and unit.",
    Facet.FRAME_RATE: "Confirm the exact rational picture cadence, transport timing and test setup.",
    Facet.PROTOCOL: "Check the documented revision, profile, direction and mode under the same setup.",
    Facet.CREDIT: "Confirm the person's identity and attributed role against the exact work or edition.",
    Facet.EVENT_DATE: "Compare advance and post-event records for the precise edition, venue and date role.",
    Facet.APPEARANCE: "Locate a primary record of the specific performance and distinguish billing from attendance.",
    Facet.QUOTE: "Check the full source turn, exact wording, speaker, date, locale and reviewed translation.",
    Facet.MEASUREMENT: "Check the raw run record, test conditions, method, statistic, sample count and unit.",
    Facet.DIAGNOSIS: "Check whether an independent test reproduced the symptom and isolated the claimed cause.",
    Facet.READING: "Identify the critic, their source and the limits of the interpretation.",
}
_EXPLANATION = {
    Comparison.MATCH: "The reviewed source agrees within its documented scope.",
    Comparison.CONTRADICTION: "The reviewed source disagrees within the same scope.",
    Comparison.VERSION_LIMIT: "The same finding is documented for another version or hardware revision.",
    Comparison.CONTEXT: "The observed subject, edition, venue, date or setup differs.",
    Comparison.BASIS: "The source describes a different basis, such as a product announcement or reported statement.",
    Comparison.FIELD: "The codec mode, attribution, date role, measurement method, or quoted turn differs.",
    Comparison.UNIT: "The two units describe different dimensions.",
    Comparison.INCOMPLETE: "The draft leaves a required version, venue, edition or setup unspecified.",
    Comparison.PASSAGE: "The exact passage or its literal values do not match the reviewed annotation.",
    Comparison.AUTHORITY: "The source's reviewed authority does not establish this kind of observation.",
    Comparison.DISPUTED: "The annotation itself has a contrary review.",
}


def _scalar_compare(left: Quantity, right: Quantity) -> Comparison:
    dimension, amount = left.normalized
    other_dimension, other_amount = right.normalized
    if dimension != other_dimension:
        return Comparison.UNIT
    return Comparison.MATCH if amount == other_amount else Comparison.CONTRADICTION


def _field_compare(left: Proposition, right: Proposition) -> Comparison:
    a, b = left.value, right.value
    if isinstance(a, Quantity) and isinstance(b, Quantity):
        return _scalar_compare(a, b)
    if isinstance(a, Measurement) and isinstance(b, Measurement):
        if (a.method, a.statistic, a.runs) != (b.method, b.statistic, b.runs):
            return Comparison.FIELD
        return _scalar_compare(a.reading, b.reading)
    if isinstance(a, Quote) and isinstance(b, Quote):
        original_a = a.translated_from.casefold() if a.translated_from else None
        original_b = b.translated_from.casefold() if b.translated_from else None
        if replace(a, literal=b.literal, locale=a.locale.casefold(), translated_from=original_a) != replace(
            b, locale=b.locale.casefold(), translated_from=original_b
        ):
            return Comparison.FIELD
    elif isinstance(a, (CodecMode, ProtocolMode)) and isinstance(b, (CodecMode, ProtocolMode)):
        if replace(a, available=b.available) != b:
            return Comparison.FIELD
    elif isinstance(a, Credit) and isinstance(b, Credit):
        if replace(a, present=b.present) != b:
            return Comparison.FIELD
    elif isinstance(a, Appearance) and isinstance(b, Appearance):
        if replace(a, performed=b.performed) != b:
            return Comparison.FIELD
    elif isinstance(a, DateReport) and isinstance(b, DateReport) and a.role is not b.role:
        return Comparison.FIELD
    elif isinstance(a, Release) and isinstance(b, Release) and a.state is not b.state:
        # An announcement and a release can both exist. Withdrawal needs a dated scope and a separate claim.
        return Comparison.FIELD
    elif isinstance(a, Diagnosis) and isinstance(b, Diagnosis) and replace(a, confirmed=b.confirmed) != b:
        return Comparison.FIELD
    return Comparison.MATCH if a == b else Comparison.CONTRADICTION


def _compare(draft: Proposition, observed: Proposition) -> Comparison:
    left, right = draft.context, observed.context
    left_without_versions = replace(left, version=None, hardware_revision=None)
    right_without_versions = replace(right, version=None, hardware_revision=None)
    if left_without_versions != right_without_versions:
        return Comparison.CONTEXT
    if draft.basis is not observed.basis:
        return Comparison.BASIS
    value = _field_compare(draft, observed)
    if (left.version, left.hardware_revision) != (right.version, right.hardware_revision):
        return Comparison.VERSION_LIMIT if value is Comparison.MATCH and draft.facet in TECHNICAL else Comparison.CONTEXT
    if not complete_scope(draft):
        return Comparison.INCOMPLETE
    return value


def _quantity(prop: Proposition) -> Quantity | None:
    if isinstance(prop.value, Quantity):
        return prop.value
    return prop.value.reading if isinstance(prop.value, Measurement) else None


def _contains_number(passage: str, expected: Quantity) -> bool:
    # A count has no explicit source unit. It requires a reviewed field annotation rather than guessing nearby numbers.
    if expected.unit is Unit.COUNT:
        return bool(re.search(rf"(?<![\w./-]){re.escape(expected.magnitude)}(?![\w./])", passage))
    return any(_scalar_compare(literal.quantity, expected) is Comparison.MATCH for literal in numeric_literals(passage))


def _date_matches(passage: str, expected: tuple[date, ...]) -> bool:
    # Compare explicit ISO dates when present. Human source annotations also cover localized dating.
    tokens = set(re.findall(r"(?<![0-9])\d{4}-\d{2}-\d{2}(?![0-9])", passage))
    return not tokens or all(value.isoformat() in tokens for value in expected)


def _literal_match(annotation: Annotation, item: AuthorizedCitation) -> tuple[str | None, bool]:
    passage = item.private_passage
    if passage is None:
        return None, False
    try:
        excerpt = annotation.excerpt.get(passage)
    except ValueError:
        return None, False
    if not excerpt.strip():
        return None, False
    prop = annotation.proposition
    if isinstance(prop.value, Quote):
        original = annotation.original_quote if prop.value.translated_from is not None else prop.value.literal
        locale = prop.value.translated_from or prop.value.locale
        return excerpt, original == excerpt and item.locale is not None and item.locale.casefold() == locale.casefold()
    number = _quantity(prop)
    if number is not None:
        return excerpt, _contains_number(excerpt, number)
    if isinstance(prop.value, Release):
        timely = prop.value.state is ReleaseState.ANNOUNCED or (
            item.published_on is not None and item.published_on >= prop.value.on
        )
        return excerpt, timely and _date_matches(excerpt, (prop.value.on,))
    if isinstance(prop.value, DateReport):
        timely = prop.value.role is not DateRole.OCCURRED or (
            item.published_on is not None and item.published_on >= prop.value.last
        )
        return excerpt, timely and _date_matches(excerpt, (prop.value.first, prop.value.last))
    return excerpt, True


def _citation(
    annotation: Annotation, item: AuthorizedCitation, comparison: Comparison, excerpt: str | None,
) -> CitedPassage:
    quote = annotation.proposition.value
    rendition = quote if isinstance(quote, Quote) and quote.translated_from and item.may_quote and item.may_translate and (
        comparison not in {Comparison.PASSAGE, Comparison.AUTHORITY, Comparison.DISPUTED}
    ) else None
    # Comparisons may use any admitted view. Reproduced text needs an additional grant and a short exact span.
    original = excerpt if excerpt is not None and len(excerpt) <= 768 and item.may_quote else None
    return CitedPassage(item.citation, annotation.id, annotation.excerpt, annotation.proposition.basis, comparison,
                        annotation.proposition.context, None if isinstance(quote, Quote) else quote, item.locale, original, rendition.literal if rendition else None,
                        rendition.locale if rendition else None, rendition.translator if rendition else None)


def _related(draft: Proposition, observed: Proposition) -> bool:
    return (draft.facet is observed.facet and draft.predicate == observed.predicate
            and draft.context.subject == observed.context.subject)


def _observations(
    proposition: Proposition, inputs: tuple[tuple[Annotation, AuthorizedClaim], ...],
) -> tuple[CitedPassage, ...]:
    refs = []
    for row, decision in inputs:
        if not _related(proposition, row.proposition):
            continue
        for item in decision.support:
            if item.citation.evidence_id != row.evidence_id:
                continue
            excerpt, match = _literal_match(row, item)
            comparison = _compare(proposition, row.proposition)
            if decision.status != "supported" and comparison in {Comparison.MATCH, Comparison.CONTRADICTION}:
                comparison = Comparison.DISPUTED
            elif item.product_version is not None and row.proposition.context.version is not None and (
                item.product_version != row.proposition.context.version
            ):
                comparison = Comparison.CONTEXT
            elif item.citation.authority not in AUTHORITY[row.proposition.basis]:
                comparison = Comparison.AUTHORITY
            elif not match:
                comparison = Comparison.PASSAGE
            refs.append(_citation(row, item, comparison, excerpt))
        # Contrary reviews of a source annotation do not certify another normalized statement.
        if _compare(proposition, row.proposition) in {Comparison.MATCH, Comparison.CONTRADICTION} and any(
            item.citation.evidence_id == row.evidence_id for item in decision.support
        ):
            refs.extend(_citation(row, item, Comparison.DISPUTED, None) for item in decision.contradictions)
    return tuple(refs)


_CODEC_NAMES = re.compile(r"\b(?:h[ .-]?26[45]|avc|hevc|av1|vp[89]|prores|dnxhr|dnxhd|mpeg[ -]?[24])\b", re.IGNORECASE)
_CODEC_ALIASES = {"avc": "h264", "hevc": "h265"}
_WIRE_NAMES = re.compile(
    r"\b(?:smpte[ -]+st[ -]+2110|st[ -]+2110|displayport|hdmi|ndi|sdi|osc|midi|aes67|dante|ptp|ltc|mtc|"
    r"art[ -]?net|sacn|dmx512|genlock)\b", re.IGNORECASE,
)
_WIRE_ALIASES = {"st2110": "smptest2110"}


def _names(pattern: re.Pattern[str], aliases: dict[str, str], raw: str) -> set[str]:
    def cleaned(value: str) -> str:
        compact = re.sub(r"[^a-z0-9]", "", value.casefold())
        return aliases.get(compact, compact)

    return {cleaned(match.group()) for match in pattern.finditer(raw)}


def _check_binding(draft: DraftText, candidate: Candidate, proposition: Proposition) -> str | None:
    quote = proposition.value
    if isinstance(quote, Quote):
        if len(candidate.quotations) != 1 or candidate.quotations[0].get(draft.body) != quote.literal:
            return "The attached quotation does not match exactly one original draft quotation."
        outside = draft.body[candidate.span.start:candidate.quotations[0].start] + draft.body[
            candidate.quotations[0].end:candidate.span.end
        ]
        if quote.translated_from is None and re.search(r"\b(?:in translation|translated from|translated by)\b", outside, re.I):
            return "The draft labels a translation but the attachment describes original wording."
    elif candidate.quotations:
        return "A quotation in this passage requires an exact quotation binding."
    number = _quantity(proposition)
    if number is not None:
        if not _contains_number(candidate.original, number):
            return "The draft text does not express the attached value and unit."
        dimension = number.normalized[0]
        if any(value.quantity.normalized[0] == dimension and value.quantity.normalized != number.normalized
               for value in candidate.quantities):
            return "This passage contains more than one value in the attached dimension. Split the measurements."
    if isinstance(proposition.value, CodecMode):
        names = _names(_CODEC_NAMES, _CODEC_ALIASES, candidate.original)
        stated = _names(_CODEC_NAMES, _CODEC_ALIASES, proposition.value.codec)
        if names and names != stated:
            return "The draft names a different codec or multiple codecs. Check each declared mode separately."
    if isinstance(proposition.value, ProtocolMode):
        names = _names(_WIRE_NAMES, _WIRE_ALIASES, candidate.original)
        stated = _names(_WIRE_NAMES, _WIRE_ALIASES, proposition.value.protocol.value.replace("_", " "))
        if names and names != stated:
            return "The draft names a different protocol or multiple protocols. Check each profile separately."
    context = proposition.context
    if proposition.facet in TECHNICAL and candidate.versions and not set(candidate.versions) <= {
        context.version, context.hardware_revision
    }:
        return "The draft names a version outside the attached claim scope."
    if isinstance(proposition.value, DateReport) and not _date_matches(
        candidate.original, (proposition.value.first, proposition.value.last)
    ):
        return "The explicit draft dates disagree with the attached scope."
    if isinstance(proposition.value, Release) and not _date_matches(candidate.original, (proposition.value.on,)):
        return "The explicit draft release date disagrees with the attachment."
    return None


def _finding(
    draft: DraftText, candidate: Candidate, proposition: Proposition | None,
    inputs: tuple[tuple[Annotation, AuthorizedClaim], ...],
) -> Finding:
    if proposition is None:
        return Finding(candidate, Status.INSUFFICIENT, (), "This extracted passage has no structured claim.",
                       "Identify the assertion and attach an exact source annotation.",
                       ("What material statement or attribution does the passage make?",))
    suggested = _VERIFY[proposition.facet]
    if (problem := _check_binding(draft, candidate, proposition)) is not None:
        return Finding(candidate, Status.INSUFFICIENT, (), problem, suggested,
                       ("Which exact part of the draft should be checked?",))
    evidence = _observations(proposition, inputs)
    comparisons = {item.comparison for item in evidence}
    questions = []
    if Comparison.DISPUTED in comparisons or {Comparison.MATCH, Comparison.CONTRADICTION} <= comparisons:
        status = Status.INSUFFICIENT
        discrepancy = "The available reviews disagree. Reconcile the original contexts before proceeding."
        questions.append("Which source or reviewed annotation resolves the disagreement?")
    elif Comparison.CONTRADICTION in comparisons:
        status = Status.CONTRADICTED
        discrepancy = _EXPLANATION[Comparison.CONTRADICTION]
        questions.append("Does the draft need a correction or an explicit competing account?")
    elif proposition.facet is Facet.READING or proposition.basis is Basis.HYPOTHESIS:
        status = Status.INTERPRETATION
        discrepancy = "The draft makes an interpretation or hypothesis that requires attribution."
        questions.append("What supports this reading, and what alternative remains plausible?")
    elif Comparison.MATCH in comparisons:
        status = Status.SUPPORTED
        discrepancy = _EXPLANATION[Comparison.MATCH]
        if proposition.facet is Facet.QUOTE:
            questions.append("Have quote and any translation rights for the intended use been reviewed separately?")
    elif Comparison.VERSION_LIMIT in comparisons:
        status = Status.VERSION_LIMITED
        discrepancy = _EXPLANATION[Comparison.VERSION_LIMIT]
        questions.append("Which reviewed source covers the draft's exact version or hardware revision?")
    else:
        status = Status.INSUFFICIENT
        discrepancy = "No current reviewed passage establishes the exact claim."
        if evidence:
            discrepancy += " " + " ".join(_EXPLANATION[reason] for reason in sorted(comparisons))
        questions.append("What current primary evidence establishes the exact claim and context?")
    return Finding(candidate, status, evidence, discrepancy, suggested, tuple(questions))


def review_draft(
    draft: DraftText, assertions: Iterable[Assertion], annotations: Iterable[Annotation], journal: DecisionJournal,
    scope: RightsScope, view_requests: Mapping[RevisionKey, RightsRequest], *,
    quote_requests: Mapping[RevisionKey, RightsRequest] | None = None,
    translation_requests: Mapping[RevisionKey, RightsRequest] | None = None,
) -> ReviewReport:
    """Compare original draft spans with current, reviewed local source readings."""
    if scope.use is not Use.VIEW:
        raise ValueError("fact_private_view_required")
    candidates = extract_claims(draft)
    bound: dict[str, Proposition] = {}
    for assertion in islice(assertions, 257):
        if len(bound) >= 256 or assertion.candidate_id in bound:
            raise ValueError("duplicate_or_oversize_fact_assertions")
        bound[assertion.candidate_id] = assertion.proposition
    notes = tuple(islice(annotations, MAX_ANNOTATIONS + 1))
    if len(notes) > MAX_ANNOTATIONS or len({(row.id, row.revision) for row in notes}) != len(notes):
        raise ValueError("duplicate_or_oversize_fact_annotations")
    ordered = tuple(sorted(notes, key=lambda row: (row.id, row.revision)))
    active = journal.authorized_passages(
        tuple(row.claim() for row in ordered), scope, view_requests,
        quote_requests=quote_requests, translation_requests=translation_requests,
    )
    inputs = tuple(zip(ordered, active, strict=True))
    findings = tuple(_finding(draft, item, bound.get(item.id), inputs) for item in candidates)
    stale = tuple(sorted(bound.keys() - {item.id for item in candidates}))
    return ReviewReport(draft.id, draft.revision, draft.digest, findings, stale)


def render_report(report: ReviewReport) -> str:
    """Plain-text fact-check handout for the local editor."""
    rows = [f"Fact check · {report.draft_id}/{report.revision}", "Editorial review required", ""]
    if report.stale_assertions:
        rows.append(f"Rebind {len(report.stale_assertions)} assertion(s) after draft edits.")
    for finding in report.findings:
        item = finding.candidate
        rows.extend((f"[{finding.status.value}] characters {item.span.start}–{item.span.end}",
                     item.original, finding.discrepancy, f"Verify — {finding.suggested_verification}"))
        for ref in finding.evidence:
            citation = ref.citation
            locator = citation.locator
            page = f", page {locator.page}" if locator.page is not None else ""
            rows.append(f"Evidence — {citation.reference}, revision {citation.source.revision},"
                        f" {locator.anchor}{page}, {locator.kind.value} {locator.start}–{locator.end},"
                        f" excerpt {ref.excerpt_span.start}–{ref.excerpt_span.end}, {ref.observed_basis.value}, {ref.comparison.value}")
            context = ref.observed_context
            qualifiers = ", ".join(part for part in (context.edition, context.version, context.hardware_revision,
                                                      context.platform, context.venue, context.setup) if part is not None)
            if qualifiers:
                rows.append(f"  Observed scope — {qualifiers}")
            reading = ref.observed_value.reading if isinstance(ref.observed_value, Measurement) else ref.observed_value
            if isinstance(reading, Quantity):
                rows.append(f"  Recorded value — {reading.magnitude} {reading.unit.value}")
            if ref.original_excerpt is not None:
                rows.append(f"  Original ({ref.original_locale or 'language unrecorded'}) — {ref.original_excerpt}")
            if ref.translated_excerpt is not None:
                rows.append(f"  Reviewed translation ({ref.translation_locale}, {ref.translator}) — {ref.translated_excerpt}")
        rows.extend(f"Open question — {question}" for question in finding.unresolved_questions)
        rows.append("")
    return "\n".join(rows)
