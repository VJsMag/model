"""Bridge from #39 issued evidence to #4/#15 journal decisions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .authority import Context
from .evidence import Hit, stable_id
from .retrieval_catalog import CatalogEntry, SourceAuthority

class JournalReader(Protocol):
    def assess_claim(self, claim: Any) -> Any: ...
    def citation(self, evidence_id: str) -> Any: ...
    def assess_rights(self, request: Any) -> Any: ...


@dataclass(frozen=True)
class JournalBinding:
    """Use a #4 RevisionKey and #15 RightsRequests from the trusted roster."""

    claim: Any
    evidence_id: str
    index_request: Any
    view_request: Any
    quote_request: Any


class JournalLineage:
    """The operator binds the canonical #39 link ID to its exact #4 records."""

    def __init__(self, journal: JournalReader, bindings: Mapping[str, JournalBinding]) -> None:
        self.journal = journal
        self.bindings = dict(bindings)

    def current_stamp(self, context: Context, hit: Hit, entry: CatalogEntry) -> str | None:
        binding = self.bindings.get(entry.id)
        if binding is None:
            return None
        index = binding.index_request
        requests = ((index, "index"), (binding.view_request, "view"), (binding.quote_request, "quote"))
        if any(
            request.scope.use != action or index.component != request.component
            or request.scope.purpose != context.purpose or index.scope.territory != request.scope.territory
            or index.scope.platform != request.scope.platform or index.scope.article_ref != request.scope.article_ref
            for request, action in requests
        ):
            return None
        claim = self.journal.assess_claim(binding.claim).assessment
        if claim.status != "supported" or binding.evidence_id not in claim.support:
            return None
        citation = self.journal.citation(binding.evidence_id)
        if (
            citation is None or citation.source.revision != hit.evidence.revision
            or citation.snapshot_sha256 != entry.source.snapshot_sha256
            or citation.reference != entry.source.canonical_uri
            or citation.locator.anchor != hit.evidence.locator
            or (entry.source.authority is SourceAuthority.OFFICIAL and citation.authority not in {
                "official_documentation", "standard", "manufacturer",
            })
        ):
            return None
        decisions = tuple(self.journal.assess_rights(request).assessment for request, _ in requests)
        if any(not decision.permitted for decision in decisions):
            return None
        return stable_id(
            "journal-lineage-v1", binding.claim.id, binding.evidence_id, citation.source.id,
            *claim.reviews, *(stamp for decision in decisions for stamp in ("", *decision.grants)),
        )
