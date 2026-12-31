"""Current source, originality and rights checks for article passages."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from enum import StrEnum
import re
from types import MappingProxyType

from .article_types import DraftPackage, Passage, PassageKind
from .culture_types import canonical, identifier
from .decision_journal import AuthorizedCitation, AuthorizedClaim, Citation, DecisionJournal
from .evidence import stable_id
from .fact_check import Comparison, Status, _finding
from .fact_claims import Annotation, Credit, Quote
from .fact_extract import DraftText, extract_claims
from .lineage import RevisionKey, text
from .rights import MediaKind, RightsRequest, RightsScope, Use


@dataclass(frozen=True)
class ReviewAccess:
    """Trusted local configuration, outside the imported article package."""

    scope: RightsScope
    view: Mapping[RevisionKey, RightsRequest]
    quote: Mapping[RevisionKey, RightsRequest] = field(default_factory=dict)
    translate: Mapping[RevisionKey, RightsRequest] = field(default_factory=dict)
    images: Mapping[RevisionKey, RightsRequest] = field(default_factory=dict)
    names: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if type(self.scope) is not RightsScope or self.scope.use is not Use.VIEW or self.scope.article_ref is None:
            raise ValueError("article_private_view_scope_required")
        identifier(self.scope.article_ref)
        for key, value in self.names.items():
            identifier(key)
            text(value, limit=160)
        for name in ("view", "quote", "translate", "images", "names"):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))


class HoldCode(StrEnum):
    SOURCE = "source_or_view_unavailable"
    CLAIM = "unsupported_or_unbound_claim"
    QUOTE = "quotation_or_attribution_unverified"
    QUOTE_RIGHTS = "quotation_permission_missing"
    TRANSLATION = "translation_or_protected_term_unverified"
    TRANSLATION_RIGHTS = "translation_permission_missing"
    OVERLAP = "review_source_overlap"
    CAPTION = "caption_support_or_credit_missing"
    IMAGE_RIGHTS = "image_reproduction_permission_missing"
    METADATA = "review_article_metadata"
    BYLINE = "candidate_byline_requires_human_confirmation"


_HIDE = frozenset({HoldCode.SOURCE, HoldCode.QUOTE, HoldCode.QUOTE_RIGHTS, HoldCode.TRANSLATION,
                   HoldCode.TRANSLATION_RIGHTS, HoldCode.OVERLAP, HoldCode.CAPTION, HoldCode.IMAGE_RIGHTS, HoldCode.BYLINE})


@dataclass(frozen=True)
class PassageCheck:
    passage: str
    holds: tuple[HoldCode, ...]
    citations: tuple[Citation, ...]
    attribution: str | None
    original_quotation: str | None
    quotation_locale: str | None

    @property
    def text_visible(self) -> bool:
        return not _HIDE.intersection(self.holds)


@dataclass(frozen=True)
class Gate:
    passages: tuple[PassageCheck, ...]
    evidence_digest: str
    metadata_hold: HoldCode | None = None


@dataclass(frozen=True)
class _Source:
    annotation: Annotation
    decision: AuthorizedClaim
    receipt: AuthorizedCitation | None


def _resolve(
    package: DraftPackage, access: ReviewAccess, journal: DecisionJournal, now: datetime,
) -> dict[str, _Source]:
    decisions = journal._resolve_authorized_claims(
        tuple(item.claim() for item in package.annotations), access.scope, access.view, now,
        private_passages=True, quote_requests=access.quote, translation_requests=access.translate,
    )
    return {
        item.id: _Source(item, decision, next((cite for cite in decision.support
                                             if cite.citation.evidence_id == item.evidence_id), None))
        for item, decision in zip(package.annotations, decisions, strict=True)
    }


_STOP_WORDS = re.compile(r"[^\W_]+", re.UNICODE)
_BYLINE = re.compile(r"^\s*(?:byline\s*[:—]|written by\s+)", re.IGNORECASE | re.MULTILINE)
_QUOTED_TEXT = re.compile(r'“[^”]+”|"[^"]+"|«[^»]+»')
_ATTRIBUTED_TEXT = re.compile(r"\b(?:said|told|replied|answered)\b", re.IGNORECASE)


def _overlap(candidate: str, excerpts: tuple[str, ...]) -> bool:
    """Flag direct eight-token overlap for originality review."""
    tokens = _STOP_WORDS.findall(candidate.casefold())
    if len(tokens) < 8:
        return False
    candidate_windows = {tuple(tokens[index:index + 8]) for index in range(len(tokens) - 7)}
    for passage in excerpts:
        source = _STOP_WORDS.findall(passage.casefold())
        if any(tuple(source[index:index + 8]) in candidate_windows for index in range(len(source) - 7)):
            return True
    return False


def _contains(value: str, term: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", value) is not None


def _image_rights(
    passage: Passage, journal: DecisionJournal, access: ReviewAccess, now: datetime,
) -> tuple[str, ...]:
    image = passage.image
    if image is None:
        return ()
    request = access.images.get(image.component)
    row = journal._store.get("media", image.component.id)
    if (request is None or request.component != image.component or request.scope != replace(access.scope, use=Use.REPRODUCE)
            or row is None):
        return ()
    media = row.data["record"]
    if (RevisionKey(**media["source"]) != image.source
            or media["kind"] not in {MediaKind.ARTWORK, MediaKind.DERIVATIVE, MediaKind.ORIGINAL_FILE}):
        return ()
    finding = journal._evaluate_rights(request, now)
    return finding.grants if finding.permitted else ()


def _grants(
    cited: AuthorizedCitation, use: Use, access: ReviewAccess, journal: DecisionJournal, now: datetime,
) -> tuple[str, ...]:
    source = cited.citation.source
    view = access.view.get(source)
    grants = access.view if use is Use.VIEW else access.quote if use is Use.QUOTE else access.translate
    request = grants.get(source)
    if view is None or request is None or request.component != view.component or request.scope != replace(access.scope, use=use):
        return ()
    decision = journal._evaluate_rights(request, now)
    return decision.grants if decision.permitted else ()


def _check_passage(
    package: DraftPackage, passage: Passage, sources: tuple[_Source, ...], access: ReviewAccess,
    journal: DecisionJournal, now: datetime,
) -> tuple[PassageCheck, tuple]:
    holds = set()
    proof = tuple(row.receipt for row in sources if row.receipt is not None and row.decision.status == "supported"
                  and row.receipt.private_passage is not None)
    if len(sources) != len(proof):
        holds.add(HoldCode.SOURCE)
    excerpts = tuple(row.private_passage for row in proof if row.private_passage is not None)
    draft = DraftText(passage.id, package.revision, passage.candidate)
    candidates = extract_claims(draft)
    bound = {item.span: item.proposition for item in passage.claims}
    if set(bound) != {item.span for item in candidates}:
        holds.add(HoldCode.CLAIM)
    inputs = tuple((item.annotation, item.decision) for item in sources)
    findings = tuple(_finding(draft, item, bound.get(item.span), inputs) for item in candidates)
    if any(item.status not in {Status.SUPPORTED, Status.INTERPRETATION} or not any(
        proof.comparison is Comparison.MATCH for proof in item.evidence
    ) for item in findings):
        holds.add(HoldCode.CLAIM)
    attribution = None
    original_quotation = None
    quotation_locale = None
    if passage.kind is PassageKind.QUOTE:
        quote = passage.claims[0].proposition.value
        assert isinstance(quote, Quote)
        attribution = access.names.get(quote.speaker)
        if (len(findings) != 1 or findings[0].status is not Status.SUPPORTED or not attribution
                or passage.candidate.strip() not in {f'“{quote.literal}”', f'"{quote.literal}"', f"«{quote.literal}»"}):
            holds.add(HoldCode.QUOTE)
        matches = tuple(item for finding in findings for item in finding.evidence if item.comparison is Comparison.MATCH)
        source_quote = next((item for item in matches if item.original_excerpt is not None), None)
        if source_quote is None:
            holds.add(HoldCode.QUOTE_RIGHTS)
        elif quote.translated_from is not None:
            original_quotation, quotation_locale = source_quote.original_excerpt, source_quote.original_locale
        if quote.translated_from is not None:
            note = passage.translation
            if (note is None or (note.original_locale, note.target_locale, note.translator)
                    != (quote.translated_from, quote.locale, quote.translator)):
                holds.add(HoldCode.TRANSLATION)
            if not any(item.translated_excerpt == quote.literal for item in matches):
                holds.add(HoldCode.TRANSLATION_RIGHTS)
        elif passage.translation is not None:
            holds.add(HoldCode.TRANSLATION)
    elif any(item.quotations for item in candidates):
        holds.add(HoldCode.QUOTE)
    else:
        literal = tuple(_STOP_WORDS.findall(passage.candidate.casefold()))
        copied = any(
            row.receipt is not None and row.receipt.private_passage is not None
            and row.annotation.excerpt.end <= len(row.receipt.private_passage)
            and tuple(_STOP_WORDS.findall(row.annotation.excerpt.get(row.receipt.private_passage).casefold())) == literal
            for row in sources
        )
        if copied or _overlap(passage.candidate, excerpts):
            holds.add(HoldCode.OVERLAP)
        if _BYLINE.search(passage.candidate):
            holds.add(HoldCode.BYLINE)

    if passage.translation is not None:
        note = passage.translation
        if (note.target_locale.casefold() != package.locale.casefold()
                or not any(item.locale is not None and item.locale.casefold() == note.original_locale.casefold()
                           for item in proof)) or any(
            not _contains(passage.candidate, term.rendering) or not any(_contains(span, term.original) for span in excerpts)
            for term in note.protected
        ):
            holds.add(HoldCode.TRANSLATION)
        if not proof or any(not item.may_translate for item in proof):
            holds.add(HoldCode.TRANSLATION_RIGHTS)

    rights = _image_rights(passage, journal, access, now)
    if passage.image is not None:
        credits = tuple(item.proposition.value for item in passage.claims if isinstance(item.proposition.value, Credit))
        if (HoldCode.CLAIM in holds or not any(item.citation.source == passage.image.source for item in proof)
                or not any(item.present and item.role == "image-credit" and access.names.get(item.artist) == passage.image.credit
                           for item in credits)):
            holds.add(HoldCode.CAPTION)
        if not rights:
            holds.add(HoldCode.IMAGE_RIGHTS)

    provenance = tuple(
        (item.citation.evidence_id, item.citation.source.id, item.citation.snapshot_sha256,
         _grants(item, Use.VIEW, access, journal, now),
         _grants(item, Use.QUOTE, access, journal, now) if passage.kind is PassageKind.QUOTE else (),
         _grants(item, Use.TRANSLATE, access, journal, now) if passage.translation else ())
        for item in proof
    )
    citations = tuple(dict.fromkeys(item.citation for item in proof))
    if holds.intersection(_HIDE):
        attribution, original_quotation, quotation_locale = None, None, None
    return PassageCheck(passage.id, tuple(sorted(holds)), citations, attribution, original_quotation, quotation_locale), (
        provenance, rights,
    )


def check_package(package: DraftPackage, access: ReviewAccess, journal: DecisionJournal, now: datetime) -> Gate:
    """Check inside the same journal transaction that records the human decision."""
    if access.scope.article_ref != package.article:
        raise PermissionError("article_scope_mismatch")
    sources = _resolve(package, access, journal, now)
    results = tuple(_check_passage(package, passage, tuple(sources[id] for id in passage.annotations), access, journal, now)
                    for passage in package.passages)
    excerpts = tuple(row.receipt.private_passage for row in sources.values()
                     if row.receipt is not None and row.receipt.private_passage is not None)
    metadata = [package.title, package.seo.title, package.seo.description, *package.seo.terms, *package.disclosures,
                *(value for entry in package.outline for value in (entry.heading, entry.intent)),
                *(item.question for item in package.unresolved)]
    for passage in package.passages:
        if passage.translation is not None:
            metadata.append(passage.translation.note)
        if passage.image is not None:
            metadata.extend((passage.image.alt_text, passage.image.requirement))
    metadata_hold = HoldCode.METADATA if any(
        _BYLINE.search(value) or (_QUOTED_TEXT.search(value) and _ATTRIBUTED_TEXT.search(value)) or _overlap(value, excerpts)
        for value in metadata
    ) else None
    review_basis = tuple(asdict(journal._exact_claim(item.claim())) for item in package.annotations)
    fingerprint = stable_id("private-article-evidence-v1", canonical({
        "scope": asdict(access.scope), "review_basis": review_basis, "metadata_hold": metadata_hold,
        "checks": [(asdict(check), receipts) for check, receipts in results],
    }))
    return Gate(tuple(row[0] for row in results), fingerprint, metadata_hold)
