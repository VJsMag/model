"""Owner-only, rebuildable SQLite index over current reviewed journal records."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from .decision_journal import DecisionJournal, MultimodalAccess, ReviewedObservation, WorkstationEvidence
from .multimodal_rank import Query, Ref, fts_expression, rank
from .multimodal_types import Channel, Modality, VISUAL, Vector, commitment, digest_value, keys, vectors
from .retrieval import normalize
from .rights import RightsScope
from .workstation_files import atomic_write, create_private, locked, private_dir, private_file, sync_directory


MAX_ROWS = 1024
MAX_BYTES = 16 * 1024**2
PAGE_SIZE = 4096
APP_ID = 0x564A4D4D


@dataclass(frozen=True)
class Entry:
    ref: Ref
    vector_basis: str | None = None
    vectors: tuple[Vector, ...] = ()


def manifest(raw: object) -> tuple[Entry, ...]:
    if type(raw) is not list or len(raw) > MAX_ROWS:
        raise ValueError("multimodal_catalog_limit")
    entries = []
    for value in raw:
        row = keys(value, "modality id vector_basis vectors")
        digest_value(row["id"])
        bundle = vectors(row["vectors"])
        if bundle:
            digest_value(row["vector_basis"])
        elif row["vector_basis"] is not None:
            raise ValueError("unexpected_embedding_basis")
        entries.append(Entry((Modality(row["modality"]), row["id"]), row["vector_basis"], bundle))
    if len({entry.ref for entry in entries}) != len(entries):
        raise ValueError("duplicate_multimodal_ref")
    return tuple(entries)


@dataclass(frozen=True)
class Material:
    label: str
    tags: tuple[str, ...]
    citation: dict
    dedup: str

    @property
    def basis(self) -> str:
        return commitment(asdict(self))

    @property
    def search_terms(self) -> str:
        features = (f"{item['name']} {item['value']:g} {item['unit']}" for item in self.citation.get("features", ()))
        return normalize(" ".join((*self.tags, *features)))


def material(record: WorkstationEvidence | ReviewedObservation) -> Material:
    if isinstance(record, WorkstationEvidence):
        citation = {**asdict(record.citation), "claim": asdict(record.claim), "version": record.version}
        dedup = commitment((record.citation.source.id, asdict(record.citation.locator), record.statement, record.version))
        return Material(record.statement, (record.version,) if record.version else (), citation, dedup)
    point = record.record
    locator = {"region": asdict(point.region) if point.region else None,
               "interval": asdict(point.interval) if point.interval else None}
    citation = {"source": asdict(point.source), "component": asdict(point.component), "snapshot_sha256": point.snapshot_sha256,
                "reference": record.reference, "authority": record.authority, "locator": locator,
                "observation": asdict(point.key), "features": [asdict(feature) for feature in point.features]}
    dedup = commitment((point.source.id, point.component.id, point.modality, locator, point.description,
                        point.tags, citation["features"]))
    return Material(point.description, point.tags, citation, dedup)


@dataclass(frozen=True)
class _Stored:
    row: int
    ref: Ref
    basis: str
    has_vectors: bool


def _index_path(root: Path, scope: RightsScope, operator: str) -> Path:
    return create_private(private_dir(root) / "multimodal") / (commitment([asdict(scope), operator]) + ".sqlite3")


@contextmanager
def _read(path: Path) -> Iterator[sqlite3.Connection]:
    path = private_file(path)
    if path.stat().st_size > MAX_BYTES or any(
        path.with_name(path.name + suffix).exists() or path.with_name(path.name + suffix).is_symlink()
        for suffix in ("-journal", "-wal", "-shm")
    ):
        raise ValueError("invalid_multimodal_index_files")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if (db.execute("PRAGMA application_id").fetchone()[0], db.execute("PRAGMA user_version").fetchone()[0]) != (APP_ID, 1):
            raise ValueError("unsupported_multimodal_index")
        yield db


def _entries(db: sqlite3.Connection) -> tuple[_Stored, ...]:
    rows = db.execute("SELECT id, modality, ref, basis, has_vectors FROM items ORDER BY id LIMIT ?", (MAX_ROWS + 1,)).fetchall()
    if len(rows) > MAX_ROWS:
        raise ValueError("multimodal_catalog_limit")
    for _, _, code, basis, present in rows:
        digest_value(code)
        digest_value(basis)
        if present not in (0, 1):
            raise ValueError("invalid_index_embedding_flag")
    return tuple(_Stored(i, (Modality(kind), code), basis, bool(present)) for i, kind, code, basis, present in rows)


def _budget(db: sqlite3.Connection) -> int:
    (budget,) = db.execute("SELECT byte_budget FROM settings WHERE id=1").fetchone()
    if type(budget) is not int or not PAGE_SIZE * 10 <= budget <= MAX_BYTES:
        raise ValueError("invalid_multimodal_budget")
    if db.execute("PRAGMA page_count").fetchone()[0] * PAGE_SIZE > budget:
        raise ValueError("multimodal_index_storage_budget")
    return budget


def _check_channels(ref: Ref, bundle: tuple[Vector, ...]) -> None:
    supported = {Channel.TEXT}
    if ref[0] in VISUAL:
        supported.add(Channel.VISUAL)
    if ref[0] is Modality.AUDIO:
        supported.add(Channel.AUDIO)
    if any(item.channel not in supported for item in bundle):
        raise ValueError("invalid_embedding_modality")


def _write(path: Path, items: dict[Ref, Material], by_ref: dict[Ref, tuple[Vector, ...]], byte_budget: int) -> int:
    if type(byte_budget) is not int or not PAGE_SIZE * 10 <= byte_budget <= MAX_BYTES or len(items) > MAX_ROWS:
        raise ValueError("invalid_multimodal_budget")
    fd, filename = tempfile.mkstemp(prefix=".multimodal-", dir=path.parent)
    os.close(fd)
    temp = Path(filename)
    try:
        try:
            with closing(sqlite3.connect(temp)) as db, db:
                db.execute(f"PRAGMA page_size={PAGE_SIZE}")
                db.execute(f"PRAGMA max_page_count={byte_budget // PAGE_SIZE}")
                db.execute("PRAGMA temp_store=MEMORY")
                db.execute(f"PRAGMA application_id={APP_ID}")
                db.execute("PRAGMA user_version=1")
                db.execute("CREATE TABLE settings (id INTEGER PRIMARY KEY, byte_budget INTEGER)")
                db.execute("INSERT INTO settings VALUES (1, ?)", (byte_budget,))
                db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, modality TEXT, ref TEXT, basis TEXT, "
                           "has_vectors INTEGER, vectors TEXT, UNIQUE(modality, ref))")
                db.execute("CREATE VIRTUAL TABLE idx USING fts5(body, tags, content='')")
                for i, (ref, item) in enumerate(sorted(items.items()), 1):
                    bundle = by_ref.get(ref, ())
                    _check_channels(ref, bundle)
                    db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?)",
                               (i, *ref, item.basis, bool(bundle), json.dumps([asdict(v) for v in bundle])))
                    db.execute("INSERT INTO idx(rowid, body, tags) VALUES (?, ?, ?)",
                               (i, normalize(item.label), item.search_terms))
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_FULL:
                raise ValueError("multimodal_index_storage_budget") from None
            raise
        size = temp.stat().st_size
        if size > byte_budget:
            raise ValueError("multimodal_index_storage_budget")
        if path.exists() or path.is_symlink():
            private_file(path)
        # Replacing the complete database leaves no old rows on the live file's free pages.
        temp.replace(path)
        sync_directory(path.parent)
        return size
    finally:
        temp.unlink(missing_ok=True)


def rebuild(root: Path, journal: DecisionJournal, scope: RightsScope, operator: str,
            entries: tuple[Entry, ...], *, byte_budget: int = MAX_BYTES) -> dict:
    path = _index_path(root, scope, operator)
    with locked(path.parent):
        return _rebuild(path, journal, scope, entries, byte_budget)


def embedding_bases(journal: DecisionJournal, scope: RightsScope, entries: tuple[Entry, ...], output: Path) -> int:
    refs = tuple(entry.ref for entry in entries)
    if any(entry.vectors for entry in entries) or len(set(refs)) != len(refs):
        raise ValueError("embedding_selection_requires_references_only")
    with journal.multimodal_access(refs, scope, frozenset(refs)) as active:
        if set(active) != set(refs) or not all(item.embed for item in active.values()):
            raise PermissionError("multimodal_embedding_rights_required")
        prepared = [(ref, material(active[ref].record)) for ref in sorted(refs)]
        rows = [{"modality": ref[0], "id": ref[1], "basis": item.basis, "citation": item.citation}
                for ref, item in prepared]
        atomic_write(output, {"schema": 1, "references": rows})
    return len(rows)


def _rebuild(path: Path, journal: DecisionJournal, scope: RightsScope, entries: tuple[Entry, ...], byte_budget: int) -> dict:
    by_ref = {entry.ref: entry for entry in entries}
    if len(by_ref) != len(entries) or len(entries) > MAX_ROWS:
        raise ValueError("invalid_multimodal_catalog")
    embedding_refs = frozenset(ref for ref, entry in by_ref.items() if entry.vectors)
    with journal.multimodal_access(tuple(by_ref), scope, embedding_refs) as active:
        if set(active) != set(by_ref):
            raise PermissionError("multimodal_catalog_requires_rights")
        items, optional = {}, {}
        unique = set()
        # Prefer an authorized embedding when two admissions represent exactly the same observation.
        for ref in sorted(active, key=lambda ref: (not active[ref].embed, ref)):
            item = material(active[ref].record)
            if item.dedup in unique:
                continue
            unique.add(item.dedup)
            items[ref] = item
            if active[ref].embed:
                entry = by_ref[ref]
                if entry.vector_basis != item.basis:
                    raise ValueError("stale_embedding_basis")
                optional[ref] = entry.vectors
        size = _write(path, items, optional, byte_budget)
        return {"indexed": len(items), "embedded": len(optional), "deduplicated": len(by_ref) - len(items), "index_bytes": size}


def _cached_vectors(db: sqlite3.Connection, rows: tuple[_Stored, ...],
                    active: dict[Ref, MultimodalAccess]) -> dict[Ref, tuple[Vector, ...]]:
    result = {}
    for entry in rows:
        if entry.has_vectors and (access := active.get(entry.ref)) is not None and access.embed:
            (body,) = db.execute("SELECT vectors FROM items WHERE id = ?", (entry.row,)).fetchone()
            bundle = vectors(json.loads(body))
            if not bundle:
                raise ValueError("corrupt_multimodal_embeddings")
            _check_channels(entry.ref, bundle)
            result[entry.ref] = bundle
    return result


def _ranked(db: sqlite3.Connection, request: Query, rows: tuple[_Stored, ...],
            by_ref: dict[Ref, tuple[Vector, ...]]) -> list[Ref]:
    selected = {entry.row: entry.ref for entry in rows if not request.modalities or entry.ref[0] in request.modalities}
    expression = fts_expression(request.text)
    lexical: tuple[Ref, ...] = ()
    if expression:
        matches = db.execute("SELECT rowid FROM idx WHERE idx MATCH ? ORDER BY bm25(idx, 1.0, 2.0), rowid",
                             (expression,))
        lexical = tuple(selected[number] for number, in matches if number in selected)
    permitted = set(selected.values())
    return rank(request, lexical, {ref: bundle for ref, bundle in by_ref.items() if ref in permitted})


def review(root: Path, journal: DecisionJournal, scope: RightsScope, operator: str,
           *, request: Query | None = None, output: Path | None = None) -> dict:
    if (request is None) != (output is None):
        raise ValueError("multimodal_query_and_output_required_together")
    path = _index_path(root, scope, operator)
    with locked(path.parent):
        return _review(path, journal, scope, request, output)


def _review(path: Path, journal: DecisionJournal, scope: RightsScope, request: Query | None, output: Path | None) -> dict:
    with _read(path) as db:
        budget = _budget(db)
        entries = _entries(db)
    refs = tuple(entry.ref for entry in entries)
    embedding_refs = frozenset(entry.ref for entry in entries if entry.has_vectors)
    with journal.multimodal_access(refs, scope, embedding_refs) as active:
        items = {ref: material(access.record) for ref, access in active.items()}
        current = {entry.ref for entry in entries if entry.ref in items and entry.basis == items[entry.ref].basis}
        # A basis change invalidates both lexical tokens and vectors. Explicit admission can load the new record.
        items = {ref: items[ref] for ref in current}
        active = {ref: active[ref] for ref in current}
        permitted_embeddings = frozenset(ref for ref in embedding_refs if ref in active and active[ref].embed)
        removed_rows = len(entries) - len(items)
        removed_vectors = len(embedding_refs) - len(permitted_embeddings)
        cached: dict[Ref, tuple[Vector, ...]] = {}
        if removed_rows or removed_vectors or (request is not None and request.vectors):
            with _read(path) as db:
                cached = _cached_vectors(db, entries, active)
        if removed_rows or removed_vectors:
            _write(path, items, cached, budget)
        status = {"removed_rows": removed_rows, "removed_vector_rows": removed_vectors}
        if request is None or output is None:
            return status
        with _read(path) as db:
            ranked = _ranked(db, request, _entries(db), cached)

    # Take a fresh time and journal snapshot so expiry or withdrawal during ranking cannot leak output.
    used_embeddings = permitted_embeddings if request.vectors else frozenset()
    with journal.multimodal_access(tuple(items), scope, used_embeddings) as current_access:
        if (set(current_access) != set(items) or any(not current_access[ref].embed for ref in used_embeddings)
                or any(material(access.record).basis != items[ref].basis for ref, access in current_access.items())):
            raise PermissionError("multimodal_rights_or_revision_changed_during_query")
        hits = [{"modality": ref[0], "id": ref[1], "description": items[ref].label, "tags": items[ref].tags,
                 "citation": items[ref].citation} for ref in ranked]
        atomic_write(output, {"schema": 1, "review_status": "human_review_required", "hits": hits})
    status["matches"] = len(hits)
    return status
