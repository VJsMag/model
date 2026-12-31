"""Decode typed private article packages. Input records contain no authority."""

from pathlib import Path
import json
from typing import Any

from .article_types import (
    DraftPackage, ImageRequirement, OpenDecision, OutlineEntry, Passage, PassageKind, ProtectedTerm,
    Section, SeoSuggestion, TextClaim, TranslationNote, Workflow,
)
from .fact_claims import Span
from .fact_io import _annotation, _array, _pairs, _proposition
from .lineage import RevisionKey

MAX_BYTES = 2 * 1024 * 1024


def _outline(*, section: str, passages: list, **fields: Any) -> OutlineEntry:
    return OutlineEntry(section=Section(section), passages=tuple(_array(passages, 32)), **fields)


def _translation(*, protected: list, **fields: Any) -> TranslationNote:
    return TranslationNote(protected=tuple(ProtectedTerm(**row) for row in _array(protected, 32)), **fields)


def _image(*, component: dict, source: dict, **fields: Any) -> ImageRequirement:
    return ImageRequirement(component=RevisionKey(**component), source=RevisionKey(**source), **fields)


def _claim(*, span: dict, proposition: dict) -> TextClaim:
    return TextClaim(Span(**span), _proposition(**proposition))


def _passage(*, kind: str, annotations: list, claims: list, translation: dict | None = None,
             image: dict | None = None, **fields: Any) -> Passage:
    return Passage(
        kind=PassageKind(kind), annotations=tuple(_array(annotations, 24)),
        claims=tuple(_claim(**row) for row in _array(claims, 24)),
        translation=None if translation is None else _translation(**translation),
        image=None if image is None else _image(**image), **fields,
    )


def _seo(*, terms: list, **fields: Any) -> SeoSuggestion:
    return SeoSuggestion(terms=tuple(_array(terms, 12)), **fields)


def _draft(
    *, workflow: str, outline: list, passages: list, annotations: list, seo: dict, disclosures: list,
    unresolved: list, **fields: Any,
) -> DraftPackage:
    return DraftPackage(
        workflow=Workflow(workflow), outline=tuple(_outline(**row) for row in _array(outline, 16)),
        passages=tuple(_passage(**row) for row in _array(passages, 32)),
        annotations=tuple(_annotation(**row) for row in _array(annotations, 64)),
        seo=_seo(**seo), disclosures=tuple(_array(disclosures, 12)),
        unresolved=tuple(OpenDecision(**row) for row in _array(unresolved, 32)), **fields,
    )


def parse_package(raw: bytes) -> DraftPackage:
    if len(raw) > MAX_BYTES:
        raise ValueError("article_package_too_large")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
        if type(data) is not dict or set(data) != {"schema_version", "package"} or (
            type(data["schema_version"]) is not int or data["schema_version"] != 1
        ):
            raise ValueError("article_package_version_required")
        return _draft(**data["package"])
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ValueError("invalid_article_package_input") from None


def load_package(path: Path) -> DraftPackage:
    with path.open("rb") as stream:
        return parse_package(stream.read(MAX_BYTES + 1))
