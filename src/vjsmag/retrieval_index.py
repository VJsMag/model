"""Private, replaceable FTS5 generations behind the live evidence authority."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import date
from enum import StrEnum
import fcntl
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
from time import perf_counter_ns
from typing import TYPE_CHECKING

from .authority import Context
from .evidence import Claim, Hit, bounded_text, stable_id
from .graph import GraphApproval
from .policy import ACCESS_SCOPES
from .retrieval_catalog import Catalog, CatalogEntry, GraphNode, RELATIONS, SourceAuthority, link_id
from .retrieval_ranking import (
    MAX_QUERY_BYTES, LocalEmbedder, LocalReranker, RerankPassage, aliases, embeddings, identifiers,
    lexical_match, mask_identifier, reciprocal_ranks, snippet, words,
)

if TYPE_CHECKING:
    from .gateway import Answer

SCHEMA_REVISION = "retrieval-v1"
APPLICATION_ID = 0x564A5352
MAX_HITS = 50
MAX_RERANK = 50


class Mode(StrEnum):
    LEXICAL = "lexical"
    HYBRID = "hybrid"
    GRAPH = "graph"


@dataclass(frozen=True)
class Scope:
    principal: str
    role: str
    purpose: str
    access: str

    def __post_init__(self) -> None:
        if self.access not in ACCESS_SCOPES or not all(
            bounded_text(value, 128) for value in (self.principal, self.role, self.purpose)
        ):
            raise ValueError("invalid_index_scope")

    @classmethod
    def from_context(cls, context: Context, access: str) -> Scope:
        return cls(*context.scope, access)


@dataclass(frozen=True)
class Filters:
    version: str | None = None
    published_since: date | None = None
    published_until: date | None = None

    def __post_init__(self) -> None:
        if (
            self.version is not None and not bounded_text(self.version, 128)
            or any(value is not None and type(value) is not date for value in (
                self.published_since, self.published_until,
            ))
            or (self.published_since is not None and self.published_until is not None
                and self.published_since > self.published_until)
        ):
            raise ValueError("invalid_search_filters")


@dataclass(frozen=True)
class CitedSnippet:
    claim_digest: str
    evidence_id: str
    source_ref: str
    source_revision: str
    snapshot_sha256: str
    uri: str
    locator: str
    version: str | None
    start: int
    end: int
    text: str
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class SearchResult:
    status: str
    reason: str
    next_step: str | None = None
    citations: tuple[CitedSnippet, ...] = ()
    hits: tuple[Hit, ...] = ()
    generation: str | None = None


@dataclass(frozen=True)
class PresentedAnswer:
    answer: Answer
    citations: tuple[CitedSnippet, ...] = ()


@dataclass(frozen=True)
class RelatedLink:
    uri: str
    relation: str
    evidence_id: str
    locator: str


@dataclass(frozen=True, order=True)
class GraphIssue:
    relation_id: str
    reason: str


@dataclass(frozen=True)
class _Document:
    hit: Hit
    entry: CatalogEntry
    lineage: str

    @property
    def exact(self) -> frozenset[str]:
        version = self.hit.evidence.version or ""
        version_alias = ""
        if re.fullmatch(r"v?[0-9]+(?:\.[0-9]+)+", version):
            version_alias = version[1:] if version.startswith("v") else "v" + version
        values = (
            self.hit.evidence.passage, self.hit.evidence.locator, version, version_alias,
            *self.entry.identifiers, *self.entry.aliases,
        )
        return identifiers(" ".join(values))


@dataclass(frozen=True)
class _Snapshot:
    fingerprint: str
    documents: tuple[_Document, ...]
    nodes: tuple[GraphNode, ...]
    relations: tuple[GraphApproval, ...]
    review_queue: tuple[GraphIssue, ...]


@dataclass(frozen=True)
class BuildResult:
    revision: str
    indexed: int
    unresolved_relations: int
    size_bytes: int
    review_queue: tuple[GraphIssue, ...] = ()


@dataclass(frozen=True)
class _State:
    fingerprint: str
    embedder: str


class _StaleGeneration(ValueError):
    pass


def _json(value: object) -> str:
    return json.dumps(value, default=lambda item: item.isoformat(), ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"), allow_nan=False)


def _private_file(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        raise ValueError("owner_only_index_required")


def _abstain(reason: str) -> SearchResult:
    steps = {
        "stale_index": "Rebuild this scope from the current reviewed evidence.",
        "lineage_unavailable": "Reconnect the local evidence and rights journal.",
        "adapter_unavailable": "Check the configured local adapter.",
        "scope_denied": "Use an authorized context for the requested scope.",
        "insufficient_evidence": "Verify the source, version and claim review for this query.",
    }
    return SearchResult("abstain", reason, steps[reason])


def _supersedes_cycle(relation: GraphApproval, successors: dict[str, list[str]]) -> bool:
    if relation.edge.predicate != "supersedes":
        return False
    pending = [relation.edge.object]
    seen = set()
    while pending:
        node = pending.pop()
        if node == relation.edge.subject:
            return True
        if node not in seen:
            seen.add(node)
            pending.extend(successors.get(node, ()))
    return False


class RetrievalIndex:
    def __init__(
        self, root: Path, scope: Scope, *, embedder: LocalEmbedder | None = None,
        reranker: LocalReranker | None = None,
    ) -> None:
        self.root = root.resolve()
        for parent in (self.root, *self.root.parents):
            marker = parent / ".git"
            if (marker.is_file() or marker.is_symlink() or (marker / "HEAD").exists()
                    or (parent / "HEAD").is_file() and (parent / "objects").is_dir()):
                raise ValueError("index_must_be_outside_git")
        root.mkdir(mode=0o700, exist_ok=True)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("owner_only_index_required")
        self.scope = scope
        self.embedder = embedder
        self.reranker = reranker
        if embedder is not None and not bounded_text(embedder.fingerprint, 128):
            raise ValueError("invalid_embedder_fingerprint")
        key = stable_id(SCHEMA_REVISION, scope.principal, scope.role, scope.purpose, scope.access)
        self._file = self.root / (key + ".sqlite3")
        self._lock_file = self.root / (key + ".lock")
        self._temp_prefix = key + ".generation-"
        self._metrics: Counter[str] = Counter()
        self._elapsed: list[int] = []

    @property
    def stats(self) -> dict:
        return {"outcomes": dict(sorted(self._metrics.items())), "latency_samples": len(self._elapsed),
                "p95_ms": sorted(self._elapsed)[math.ceil(.95 * len(self._elapsed)) - 1] / 1e6
                if self._elapsed else None}

    def _matches(self, context: Context) -> bool:
        with context.authority.snapshot():
            return context in context.authority._contexts and context.scope == (
                self.scope.principal, self.scope.role, self.scope.purpose,
            )

    @contextmanager
    def _lock(self, generation_file: Path | None = None) -> Iterator[None]:
        lock_file = generation_file.with_suffix(".lock") if generation_file else self._lock_file
        prefix = generation_file.stem + ".generation-" if generation_file else self._temp_prefix
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            _private_file(lock_file)
            fcntl.flock(fd, fcntl.LOCK_EX)
            for abandoned in self.root.glob(prefix + "*"):
                _private_file(abandoned)
                abandoned.unlink()
            yield
        finally:
            os.close(fd)

    def _snapshot(self, context: Context, claims: tuple[Claim, ...], catalog: Catalog) -> _Snapshot:
        if len(claims) > 200:
            raise ValueError("claim_limit")
        entries = {item.id: item for item in catalog.entries}
        documents: dict[str, _Document] = {}
        today = context.authority.now().date()
        for claim in claims:
            for evidence in context.authority.indexable(context, claim):
                if evidence.access != self.scope.access:
                    continue
                key = link_id(claim.digest, evidence.id)
                entry = entries.get(key)
                if (
                    entry is None or entry.source.source_ref != evidence.source_ref
                    or entry.source.revision != evidence.revision or entry.source.verified_on > today
                ):
                    continue
                hit = Hit(claim, evidence)
                stamp = catalog.lineage.current_stamp(context, hit, entry)
                if bounded_text(stamp, 1024):
                    assert stamp is not None
                    documents[key] = _Document(hit, entry, stamp)
        ordered = tuple(documents[key] for key in sorted(documents))
        if not context.authority._indexable_batch(context, tuple(item.hit for item in ordered)):
            ordered = ()
            documents.clear()
        nodes = tuple(sorted((node for node in catalog.nodes if node.link in documents), key=lambda node: node.id))
        node_ids = {node.id for node in nodes}
        eligible = {relation for relation in catalog.relations
                    if link_id(relation.claim_digest, relation.edge.evidence_id) in documents}
        relation_list = tuple(sorted((
            relation for relation in eligible if relation in context.authority.graph_approvals
            and relation.edge.predicate in RELATIONS
            and relation.edge.subject in node_ids and relation.edge.object in node_ids
        ), key=lambda relation: (relation.edge, relation.claim_digest)))
        successors: dict[str, list[str]] = {}
        for relation in relation_list:
            if relation.edge.predicate == "supersedes":
                successors.setdefault(relation.edge.subject, []).append(relation.edge.object)
        cycles = {relation for relation in relation_list if _supersedes_cycle(relation, successors)}
        valid = tuple(item for item in relation_list if item not in cycles)
        review_queue = tuple(sorted(
            GraphIssue(stable_id("graph-review-v1", _json(asdict(relation))),
                       "supersedes_cycle" if relation in cycles else "relation_unresolved")
            for relation in eligible - set(valid)
        ))
        fingerprint = stable_id(
            SCHEMA_REVISION, _json([(asdict(item.entry), item.lineage) for item in ordered]),
            _json([asdict(node) for node in nodes]), _json([asdict(item) for item in valid]),
        )
        return _Snapshot(fingerprint, ordered, nodes, valid, review_queue)

    def _state(self, db: sqlite3.Connection) -> _State:
        if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise ValueError("invalid_index_format")
        row = db.execute("SELECT fingerprint, embedder FROM generation").fetchone()
        if row is None:
            raise ValueError("invalid_index_generation")
        return _State(*row)

    def _open(self) -> sqlite3.Connection:
        _private_file(self._file)
        return sqlite3.connect(self._file.as_uri() + "?mode=ro&immutable=1", uri=True)

    def _discard_if_stale(self, fingerprint: str) -> bool:
        with self._lock():
            try:
                with closing(self._open()) as db:
                    stale = self._state(db).fingerprint != fingerprint
            except FileNotFoundError:
                return False
            if stale:
                self._file.unlink()
            return stale

    def invalidate(self, context: Context, claims: tuple[Claim, ...], catalog: Catalog) -> bool:
        """Purge this partition if a control-plane change invalidated its generation."""
        if not self._matches(context):
            raise PermissionError("scope_denied")
        with context.authority.snapshot():
            current = self._snapshot(context, claims, catalog)
            return self._discard_if_stale(current.fingerprint)

    def purge_revoked_source(self, source_ref: str) -> None:
        """Private control-plane hook, called after the authority withdraws a source."""
        if not bounded_text(source_ref, 1024):
            raise ValueError("invalid_source_reference")
        for path in sorted(self.root.glob("*.sqlite3")):
            if not re.fullmatch(r"[a-f0-9]{64}", path.stem):
                continue
            with self._lock(path):
                try:
                    _private_file(path)
                except FileNotFoundError:
                    continue
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                    self._state(db)
                    affected = db.execute("SELECT 1 FROM links WHERE source_ref=? LIMIT 1", (source_ref,)).fetchone()
                if affected:
                    path.unlink()

    def _write(self, snapshot: _Snapshot, vectors: tuple[tuple[float, ...], ...]) -> int:
        fd, name = tempfile.mkstemp(prefix=self._temp_prefix, dir=self.root)
        os.close(fd)
        temp = Path(name)
        try:
            with closing(sqlite3.connect(temp)) as db:
                db.executescript(f"""
                    PRAGMA secure_delete=ON;
                    PRAGMA application_id={APPLICATION_ID};
                    CREATE TABLE generation (fingerprint TEXT NOT NULL, embedder TEXT NOT NULL);
                    CREATE TABLE links (
                        slot INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, source_ref TEXT NOT NULL,
                        revision TEXT NOT NULL, evidence_id TEXT NOT NULL, claim_digest TEXT NOT NULL,
                        metadata TEXT NOT NULL, vector TEXT
                    );
                    CREATE VIRTUAL TABLE lexical USING fts5(passage, aliases, identifiers, locator, content='');
                    CREATE TABLE graph (slot INTEGER PRIMARY KEY, record TEXT NOT NULL);
                """)
                with db:
                    db.execute("INSERT INTO generation VALUES (?, ?)", (
                        snapshot.fingerprint, self.embedder.fingerprint if self.embedder else "",
                    ))
                    for slot, item in enumerate(snapshot.documents, 1):
                        entry, evidence = item.entry, item.hit.evidence
                        db.execute("INSERT INTO links VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                            slot, entry.id, entry.source.source_ref, entry.source.revision,
                            entry.evidence_id, entry.claim_digest, _json(asdict(entry.source)),
                            _json(vectors[slot - 1]) if vectors else None,
                        ))
                        db.execute("INSERT INTO lexical(rowid, passage, aliases, identifiers, locator) VALUES (?, ?, ?, ?, ?)", (
                            slot, aliases(evidence.passage), aliases(" ".join((*entry.aliases, *entry.identifiers))),
                            " ".join(mask_identifier(value) for value in sorted(item.exact)), aliases(evidence.locator),
                        ))
                    db.executemany("INSERT INTO graph(record) VALUES (?)", ((row,) for row in self._graph_rows(snapshot)))
            size = temp.stat().st_size
            os.replace(temp, self._file)
            directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            return size
        finally:
            temp.unlink(missing_ok=True)

    def rebuild(self, context: Context, claims: tuple[Claim, ...], catalog: Catalog) -> BuildResult:
        if not self._matches(context):
            raise PermissionError("scope_denied")
        with context.authority.snapshot() as epoch:
            snapshot = self._snapshot(context, claims, catalog)
        vectors = embeddings(self.embedder, tuple(
            document.hit.evidence.passage for document in snapshot.documents
        )) if self.embedder and snapshot.documents else ()
        with context.authority.snapshot() as end_epoch:
            current = self._snapshot(context, claims, catalog)
            if epoch != end_epoch or current.fingerprint != snapshot.fingerprint:
                self._discard_if_stale(current.fingerprint)
                raise ValueError("stale_index")
            with self._lock():
                size = self._write(snapshot, vectors)
        revision = stable_id("retrieval-generation-v1", snapshot.fingerprint,
                             self.embedder.fingerprint if self.embedder else "")
        return BuildResult(revision, len(snapshot.documents), len(snapshot.review_queue), size, snapshot.review_queue)

    @staticmethod
    def _graph_rows(snapshot: _Snapshot) -> tuple[str, ...]:
        documents = {item.entry.id: item for item in snapshot.documents}
        nodes = []
        for node in snapshot.nodes:
            document = documents[node.link]
            source = document.entry.source
            nodes.append(_json({"type": "node", **asdict(node), "source_revision": source.revision,
                                "verified_on": source.verified_on, "access": document.hit.evidence.access}))
        return (*nodes, *(_json({"type": "edge", **asdict(relation.edge), "claim_digest": relation.claim_digest})
                          for relation in snapshot.relations))

    def graph_jsonl(self, context: Context, claims: tuple[Claim, ...], catalog: Catalog) -> str:
        if not self._matches(context):
            raise PermissionError("scope_denied")
        with context.authority.snapshot():
            current = self._snapshot(context, claims, catalog)
            if self._discard_if_stale(current.fingerprint):
                return ""
            try:
                with self._lock(), closing(self._open()) as db:
                    if self._state(db).fingerprint != current.fingerprint:
                        return ""
                    return "".join(row + "\n" for row in self._graph_rows(current))
            except FileNotFoundError:
                return ""

    def related(
        self, node_id: str, context: Context, claims: tuple[Claim, ...], catalog: Catalog,
        *, exclude_uris: tuple[str, ...] = (),
    ) -> tuple[RelatedLink, ...]:
        if not self._matches(context):
            raise PermissionError("scope_denied")
        with context.authority.snapshot():
            snapshot = self._snapshot(context, claims, catalog)
            if self._discard_if_stale(snapshot.fingerprint):
                return ()
            try:
                with self._lock(), closing(self._open()) as db:
                    if self._state(db).fingerprint != snapshot.fingerprint:
                        return ()
            except FileNotFoundError:
                return ()
            nodes = {node.id: node for node in snapshot.nodes}
            if node_id not in nodes:
                return ()
            excluded = {nodes[node_id].canonical_uri, *nodes[node_id].former_uris, *exclude_uris}
            documents = {item.entry.id: item for item in snapshot.documents}
            result: dict[str, RelatedLink] = {}
            for relation in snapshot.relations:
                edge = relation.edge
                if edge.subject != node_id and edge.object != node_id:
                    continue
                target = nodes[edge.object if edge.subject == node_id else edge.subject]
                if target.canonical_uri not in excluded:
                    support = documents[link_id(relation.claim_digest, edge.evidence_id)].hit.evidence
                    result.setdefault(target.canonical_uri, RelatedLink(
                        target.canonical_uri, edge.predicate, support.id, support.locator,
                    ))
            return tuple(result[uri] for uri in sorted(result))

    @staticmethod
    def _graph_order(
        snapshot: _Snapshot, eligible: dict[str, _Document], query: str,
    ) -> tuple[str, ...]:
        tokens = set(words(query))
        anchors = {node.id for node in snapshot.nodes if any(
            node_terms and node_terms <= tokens
            for name in (node.id, *node.aliases) if (node_terms := set(words(name)))
        )}
        matches: dict[str, int] = {}
        for relation in snapshot.relations:
            edge = relation.edge
            key = link_id(relation.claim_digest, edge.evidence_id)
            if key in eligible and (edge.subject in anchors or edge.object in anchors):
                score = len(set(words(edge.predicate)) & tokens)
                matches[key] = max(score, matches.get(key, 0))
        return tuple(sorted(matches, key=lambda key: (-matches[key], key)))

    @staticmethod
    def _eligible(snapshot: _Snapshot, query: str, filters: Filters) -> dict[str, _Document]:
        exact = identifiers(query)
        result = {}
        for item in snapshot.documents:
            date_value = item.entry.source.published_on
            if (
                exact <= item.exact
                and (filters.version is None or filters.version == item.hit.evidence.version)
                and (filters.published_since is None or date_value is not None and date_value >= filters.published_since)
                and (filters.published_until is None or date_value is not None and date_value <= filters.published_until)
            ):
                result[item.entry.id] = item
        return result

    @staticmethod
    def _authority(item: _Document) -> int:
        classification = item.entry.source.authority
        if classification is SourceAuthority.OFFICIAL and item.hit.evidence.version:
            return 0
        if classification in {SourceAuthority.OFFICIAL, SourceAuthority.PRIMARY}:
            return 1
        return 2 if classification is SourceAuthority.REVIEWED_REFERENCE else 3

    def _rank(
        self, eligible: dict[str, _Document], lexical: tuple[str, ...],
        graph: tuple[str, ...], vectors: dict[str, tuple[float, ...]], query: str, mode: Mode,
        check_dispatch: Callable[[], None],
    ) -> tuple[tuple[str, tuple[str, ...]], ...]:
        semantic: tuple[str, ...] = ()
        if mode is Mode.HYBRID:
            if self.embedder is None:
                raise ValueError("adapter_unavailable")
            encoded = embeddings(self.embedder, (query,))[0]
            similarity = {key: sum(a * b for a, b in zip(vector, encoded, strict=True))
                          for key, vector in vectors.items()}
            semantic = tuple(sorted((key for key, value in similarity.items() if value >= .25),
                                    key=lambda key: (-similarity[key], key)))
        scores = reciprocal_ranks(lexical, semantic, graph)
        authority = {key: self._authority(eligible[key]) for key in scores}
        order = sorted(scores, key=lambda key: (authority[key], -scores[key], key))
        reranked: set[str] = set()
        if mode is Mode.HYBRID and self.reranker is not None and order:
            prefix = order[:MAX_RERANK]
            check_dispatch()
            rated = self.reranker.score(query, tuple(RerankPassage(key, eligible[key].hit.evidence.passage)
                                                     for key in prefix))
            if type(rated) is not tuple or len(rated) != len(prefix) or any(
                type(value) not in (int, float) or not math.isfinite(value) for value in rated
            ):
                raise ValueError("adapter_unavailable")
            ranking = dict(zip(prefix, rated, strict=True))
            order = sorted(prefix, key=lambda key: (authority[key], -ranking[key], -scores[key], key)) + order[MAX_RERANK:]
            reranked = set(prefix)
        return tuple((key, tuple(reason for reason, members in (
            ("lexical", lexical), ("embedding", semantic), ("reviewed_relation", graph), ("reranked", reranked),
        ) if key in members)) for key in order)

    def query(
        self, query: str, claims: tuple[Claim, ...], context: Context, catalog: Catalog, *,
        mode: Mode = Mode.LEXICAL, filters: Filters = Filters(), limit: int = 5,
    ) -> SearchResult:
        started = perf_counter_ns()
        try:
            result = self._query(query, claims, context, catalog, mode, filters, limit)
        except (OSError, sqlite3.Error):
            result = _abstain("lineage_unavailable")
        self._metrics[result.reason] += 1
        self._elapsed.append(perf_counter_ns() - started)
        if len(self._elapsed) > 1024:
            del self._elapsed[0]
        return result

    def present_answer(
        self, query: str, claims: tuple[Claim, ...], context: Context, catalog: Catalog, *,
        mode: Mode = Mode.LEXICAL, filters: Filters = Filters(), limit: int = 5,
    ) -> PresentedAnswer:
        """Compose a gateway extract and recheck ledger rights at the presentation boundary."""
        from .gateway import Answer, answer

        result = self.query(query, claims, context, catalog, mode=mode, filters=filters, limit=limit)
        if not result.hits:
            return PresentedAnswer(Answer(result.reason))
        proposed = answer(result.hits, context)
        if proposed.status != "extractive_candidate":
            return PresentedAnswer(Answer(proposed.status))
        try:
            with context.authority.snapshot():
                current = self._snapshot(context, claims, catalog)
                if current.fingerprint != result.generation:
                    self._discard_if_stale(current.fingerprint)
                    return PresentedAnswer(Answer("stale_index"))
                with self._lock(), closing(self._open()) as db:
                    if self._state(db).fingerprint != current.fingerprint:
                        return PresentedAnswer(Answer("stale_index"))
                if not context.authority.verify_hits(context, result.hits, ("index", "retrieve", "infer")):
                    return PresentedAnswer(Answer("denied"))
                citations = tuple(item for item in result.citations if item.evidence_id in proposed.cited_ids)
                if {item.evidence_id for item in citations} != set(proposed.cited_ids):
                    return PresentedAnswer(Answer("denied"))
                return PresentedAnswer(proposed, citations)
        except FileNotFoundError:
            return PresentedAnswer(Answer("stale_index"))
        except (OSError, sqlite3.Error):
            return PresentedAnswer(Answer("lineage_unavailable"))

    def _query(
        self, query: str, claims: tuple[Claim, ...], context: Context, catalog: Catalog,
        mode: Mode, filters: Filters, limit: int,
    ) -> SearchResult:
        if type(limit) is not int or not 1 <= limit <= MAX_HITS or type(mode) is not Mode:
            raise ValueError("invalid_query_options")
        if not self._matches(context):
            return _abstain("scope_denied")
        if not bounded_text(query, MAX_QUERY_BYTES) or not 1 <= len(words(query)) <= 64:
            return _abstain("insufficient_evidence")
        with context.authority.snapshot() as epoch:
            snapshot = self._snapshot(context, claims, catalog)
            eligible = self._eligible(snapshot, query, filters)
            vectors: dict[str, tuple[float, ...]] = {}
            lexical: tuple[str, ...] = ()
            try:
                with self._lock(), closing(self._open()) as db:
                    state = self._state(db)
                    if state.fingerprint != snapshot.fingerprint:
                        self._file.unlink()
                        return _abstain("stale_index")
                    if mode is Mode.HYBRID and (
                        self.embedder is None or self.embedder.fingerprint != state.embedder
                    ):
                        return _abstain("adapter_unavailable")
                    matched = db.execute("""
                        SELECT links.id FROM lexical JOIN links ON lexical.rowid=links.slot
                        WHERE lexical MATCH ? ORDER BY bm25(lexical, 1, 2, 4, 1), links.id
                    """, (lexical_match(query),))
                    lexical = tuple(key for (key,) in matched if key in eligible)
                    if mode is Mode.HYBRID:
                        vectors = {key: tuple(json.loads(raw)) for key, raw in db.execute(
                            "SELECT id, vector FROM links WHERE vector IS NOT NULL",
                        ) if key in eligible}
            except FileNotFoundError:
                return _abstain("stale_index")
        graph = self._graph_order(snapshot, eligible, query) if mode is Mode.GRAPH else ()

        def check_dispatch() -> None:
            with context.authority.snapshot() as current_epoch:
                current = self._snapshot(context, claims, catalog)
                if current_epoch != epoch or current.fingerprint != snapshot.fingerprint:
                    self._discard_if_stale(current.fingerprint)
                    raise _StaleGeneration

        try:
            ranked = self._rank(eligible, lexical, graph, vectors, query, mode, check_dispatch)[:limit]
        except _StaleGeneration:
            return _abstain("stale_index")
        except (ValueError, RuntimeError, OSError):
            try:
                check_dispatch()
            except _StaleGeneration:
                return _abstain("stale_index")
            return _abstain("adapter_unavailable")
        with context.authority.snapshot() as end_epoch:
            latest = self._snapshot(context, claims, catalog)
            if end_epoch != epoch or latest.fingerprint != snapshot.fingerprint:
                self._discard_if_stale(latest.fingerprint)
                return _abstain("stale_index")
            if not ranked:
                return _abstain("insufficient_evidence")
            try:
                with self._lock(), closing(self._open()) as db:
                    if self._state(db) != state:
                        return _abstain("stale_index")
            except FileNotFoundError:
                return _abstain("stale_index")
            considered = tuple(item.hit for item in snapshot.documents)
            issued = context.authority._issue_ranked(
                context, end_epoch, considered, tuple(eligible[key].hit for key, _ in ranked),
            )
            if len(issued) != len(ranked):
                return _abstain("insufficient_evidence")
            citations = []
            for key, reasons in ranked:
                item = eligible[key]
                evidence = item.hit.evidence
                start, end, quote = snippet(evidence.passage, query)
                citations.append(CitedSnippet(
                    item.entry.claim_digest, evidence.id, evidence.source_ref, evidence.revision,
                    item.entry.source.snapshot_sha256, item.entry.source.canonical_uri,
                    evidence.locator, evidence.version, start, end, quote, reasons,
                ))
            return SearchResult("supported", "current_reviewed_evidence", citations=tuple(citations), hits=issued,
                                generation=snapshot.fingerprint)
