"""Reviewed metadata and graph contracts for the persistent retrieval index."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
import re
from typing import Protocol

from .authority import Context
from .evidence import Hit, bounded_text, stable_id
from .graph import GraphApproval


class SourceAuthority(StrEnum):
    OFFICIAL = "official"
    PRIMARY = "primary"
    REVIEWED_REFERENCE = "reviewed_reference"
    SUMMARY = "summary"


def link_id(claim_digest: str, evidence_id: str) -> str:
    return stable_id("retrieval-link-v1", claim_digest, evidence_id)


@dataclass(frozen=True)
class SourceMetadata:
    source_ref: str
    revision: str
    canonical_uri: str
    publisher: str
    authority: SourceAuthority
    locale: str
    verified_on: date
    snapshot_sha256: str
    published_on: date | None = None

    def __post_init__(self) -> None:
        if (
            not all(bounded_text(value, 1024) for value in (
                self.source_ref, self.revision, self.canonical_uri, self.publisher, self.locale,
            )) or type(self.authority) is not SourceAuthority
            or type(self.verified_on) is not date or (
                self.published_on is not None and type(self.published_on) is not date
            ) or not re.fullmatch(r"[a-f0-9]{64}", self.snapshot_sha256)
        ):
            raise ValueError("invalid_source_metadata")


@dataclass(frozen=True)
class CatalogEntry:
    claim_digest: str
    evidence_id: str
    source: SourceMetadata
    aliases: tuple[str, ...] = ()
    identifiers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not all(re.fullmatch(r"[a-f0-9]{64}", value) for value in (self.claim_digest, self.evidence_id)):
            raise ValueError("invalid_link_metadata")
        for group in (self.aliases, self.identifiers):
            if type(group) is not tuple or len(group) > 24 or not all(bounded_text(value, 128) for value in group):
                raise ValueError("invalid_search_metadata")

    @property
    def id(self) -> str:
        return link_id(self.claim_digest, self.evidence_id)


class Lineage(Protocol):
    def current_stamp(self, context: Context, hit: Hit, entry: CatalogEntry) -> str | None:
        """Return a stable proof stamp while this exact link can be indexed and read."""
        ...


NODE_KINDS = frozenset({
    "article", "author", "artist", "software", "hardware", "protocol", "festival",
    "event", "venue", "tutorial", "video", "download", "reference", "topic",
    "technology", "historical_occurrence",
})
RELATIONS = frozenset({"authored_by", "performed_at", "uses_version", "illustrates", "requires", "links_to", "supersedes"})


@dataclass(frozen=True)
class GraphNode:
    id: str
    kind: str
    canonical_uri: str
    link: str
    aliases: tuple[str, ...] = ()
    former_uris: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in NODE_KINDS or not all(
            bounded_text(value, 1024) for value in (self.id, self.canonical_uri, self.link)
        ):
            raise ValueError("invalid_graph_node")
        for group in (self.aliases, self.former_uris):
            if type(group) is not tuple or len(group) > 24 or not all(bounded_text(value, 512) for value in group):
                raise ValueError("invalid_graph_metadata")


@dataclass(frozen=True)
class Catalog:
    entries: tuple[CatalogEntry, ...]
    lineage: Lineage
    nodes: tuple[GraphNode, ...] = ()
    relations: tuple[GraphApproval, ...] = ()

    def __post_init__(self) -> None:
        if len(self.entries) > 500 or len(self.nodes) > 500 or len(self.relations) > 1000:
            raise ValueError("catalog_limit")
        if len({item.id for item in self.entries}) != len(self.entries) or len({
            node.id for node in self.nodes
        }) != len(self.nodes):
            raise ValueError("duplicate_catalog_key")
