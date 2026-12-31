"""Private FTS5 cache, review queue, and recovery for the workstation CLI."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from uuid import uuid4

from ._journal_store import APPLICATION_ID
from .decision_journal import DecisionJournal, WorkstationEvidence
from .retrieval import normalize
from .rights import RightsScope, Use
from .workstation_files import (
    Config, atomic_write, config, create_private, digest_value, encode, file_digest, json_private,
    keys, private_dir, private_file, scalar, sync_directory,
)

CATALOG_LIMIT = 5000
INDEX_VERSION = "workstation-fts-v1"
INDEX_APPLICATION_ID = 0x564A5346
BACKUP_NAMES = ("config.json", "decisions.sqlite3", "catalog.json", "drafts.json")


class IndexUnavailable(ValueError):
    pass


def catalog(raw: object) -> tuple[str, ...]:
    if type(raw) is not list or len(raw) > CATALOG_LIMIT:
        raise ValueError("invalid_binding_catalog")
    codes = tuple(digest_value(item) for item in raw)
    if len(set(codes)) != len(codes):
        raise ValueError("duplicate_binding")
    return tuple(sorted(codes))


def initialize(root: Path, raw: object, approved_journal: Path | None = None, expected_digest: str | None = None) -> None:
    selected = config(raw)
    if (approved_journal is None) != (expected_digest is None):
        raise ValueError("journal_and_digest_required_together")
    if (root / "config.json").exists():
        if json_private(root / "config.json") != raw or (root / "quarantine.json").exists():
            raise ValueError("workstation_already_initialized")
        return
    if (root / "quarantine.json").exists():
        raise ValueError("restored_workstation_requires_reconciliation")
    for folder in ("journal", "drafts"):
        create_private(root / folder)
    if approved_journal is not None:
        _verify_export(approved_journal, digest_value(expected_digest))
        dest = root / "journal" / "decisions.sqlite3"
        with tempfile.TemporaryDirectory(prefix=".admit-", dir=dest.parent) as folder:
            staged = Path(folder) / dest.name
            _sqlite_backup(approved_journal, staged)
            _verify_export(approved_journal, digest_value(expected_digest))
            staged.replace(dest)
            sync_directory(dest.parent)
    else:
        with DecisionJournal(root / "journal", reviewers=selected.reviewers):
            pass
    if not (root / "catalog.json").exists():
        atomic_write(root / "catalog.json", [])
    atomic_write(root / "config.json", raw)


def quarantined(root: Path) -> bool:
    return (root / "quarantine.json").exists() or (root / "quarantine.json").is_symlink()


@contextmanager
def knowledge(
    root: Path, selected: Config, ids: tuple[str, ...], *, quotation: bool = False,
) -> Iterator[tuple[WorkstationEvidence, ...]]:
    if quarantined(root):
        raise PermissionError("restored_workstation_requires_reconciliation")
    scopes: tuple[RightsScope, ...] = (selected.scope(Use.INDEX), selected.scope(Use.VIEW))
    if quotation:
        scopes += (selected.scope(Use.QUOTE),)
    with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
        with journal.workstation_evidence(ids, scopes) as records:
            yield records


def _fingerprint(records: tuple[WorkstationEvidence, ...]) -> str:
    # New review metadata is not indexed. Preserve v1 cache identities.
    indexed = [{key: value for key, value in asdict(item).items() if key not in {"limitations", "claim_kind", "source_version"}}
               for item in records]
    return sha256(encode([INDEX_VERSION, indexed])).hexdigest()


def _open(path: Path) -> sqlite3.Connection:
    uri = private_file(path).resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=5)


def _identity(db: sqlite3.Connection, *, application_id: int, version: int = 1) -> None:
    if (db.execute("PRAGMA quick_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA application_id").fetchone() != (application_id,)
            or db.execute("PRAGMA user_version").fetchone() != (version,)):
        raise ValueError("sqlite_identity_or_integrity_invalid")


def rebuild(root: Path, selected: Config, ids: tuple[str, ...], *, save_catalog: bool) -> int:
    with knowledge(root, selected, ids) as approved:
        if save_catalog and {row.binding_id for row in approved} != set(ids):
            raise PermissionError("catalog_contains_unapproved_bindings")
        fd, local = tempfile.mkstemp(prefix=".fts-", dir=root)
        os.close(fd)
        temp = Path(local)
        try:
            with closing(sqlite3.connect(temp)) as db, db:
                db.execute(f"PRAGMA application_id={INDEX_APPLICATION_ID}")
                db.execute("PRAGMA user_version=1")
                db.execute("CREATE TABLE generation (digest TEXT NOT NULL)")
                # Only tokens persist in the cache. Passage and provenance always come from the live journal.
                db.execute("CREATE VIRTUAL TABLE idx USING fts5(body, content='')")
                db.execute("INSERT INTO generation VALUES (?)", (_fingerprint(approved),))
                db.executemany("INSERT INTO idx(rowid,body) VALUES (?,?)",
                               ((i, normalize(row.statement + " " + row.passage)) for i, row in enumerate(approved, 1)))
            with temp.open("rb") as stream:
                os.fsync(stream.fileno())
            if save_catalog:
                atomic_write(root / "catalog.json", list(ids), replace=True)
            index = root / "index.sqlite3"
            if index.exists() or index.is_symlink():
                private_file(index)
            temp.replace(index)
            sync_directory(root)
        finally:
            temp.unlink(missing_ok=True)
        return len(approved)


def _check_index(db: sqlite3.Connection, approved: tuple[WorkstationEvidence, ...]) -> None:
    _identity(db, application_id=INDEX_APPLICATION_ID)
    if db.execute("SELECT digest FROM generation").fetchall() != [(_fingerprint(approved),)]:
        raise IndexUnavailable("index_stale_recover")


def index_status(root: Path, selected: Config) -> str:
    if quarantined(root):
        return "quarantined"
    if not (root / "index.sqlite3").exists():
        return "not_built"
    try:
        ids = catalog(json_private(root / "catalog.json"))
        with knowledge(root, selected, ids) as approved, closing(_open(root / "index.sqlite3")) as db:
            _check_index(db, approved)
    except (OSError, sqlite3.Error, ValueError):
        return "stale_or_corrupt"
    return "ready"


def _rank(root: Path, query: str, approved: tuple[WorkstationEvidence, ...], limit: int) -> tuple[WorkstationEvidence, ...]:
    words = tuple(dict.fromkeys(re.findall(r"[^\W_]+", normalize(query), re.UNICODE)))[:40]
    if not words:
        return ()
    match = " AND ".join('"' + word + '"' for word in words)
    try:
        with closing(_open(root / "index.sqlite3")) as db:
            _check_index(db, approved)
            ranked = db.execute("SELECT rowid FROM idx WHERE idx MATCH ? ORDER BY bm25(idx), rowid LIMIT ?",
                                (match, limit)).fetchall()
            if any(not 1 <= rowid <= len(approved) for rowid, in ranked):
                raise IndexUnavailable("index_stale_recover")
    except (OSError, sqlite3.Error, ValueError):
        raise IndexUnavailable("index_unavailable_recover") from None
    return tuple(approved[rowid - 1] for rowid, in ranked)


def search(root: Path, selected: Config, query: str, output: Path, *, limit: int = 5) -> int:
    if not 1 <= limit <= 20:
        raise ValueError("invalid_search_limit")
    ids = catalog(json_private(root / "catalog.json"))
    with knowledge(root, selected, ids) as approved:
        ranked = _rank(root, scalar(query, 1024), approved, limit)
        # Search returns reference metadata. Reading a passage is a distinct operator request.
        atomic_write(output, [{"binding_id": item.binding_id, "version": item.version, "statement": item.statement,
                               "citation": asdict(item.citation)} for item in ranked])
        return len(ranked)


def citations(root: Path, selected: Config, ids: tuple[str, ...], output: Path, *, quote: bool = False) -> int:
    if not ids or not set(ids) <= set(catalog(json_private(root / "catalog.json"))):
        raise PermissionError("binding_not_in_catalog")
    with knowledge(root, selected, ids, quotation=quote) as approved:
        if len(approved) != len(ids):
            raise PermissionError("evidence_or_rights_no_longer_current")
        atomic_write(output, {
            "status": "DRAFT FOR HUMAN REVIEW" if quote else "local_evidence_view",
            "entries": [asdict(item) for item in approved],
        })
        return len(approved)


def queue_draft(root: Path, selected: Config, ids: tuple[str, ...]) -> str:
    if not ids or not set(ids) <= set(catalog(json_private(root / "catalog.json"))):
        raise PermissionError("binding_not_in_catalog")
    with knowledge(root, selected, ids, quotation=True) as approved:
        if len(approved) != len(ids):
            raise PermissionError("evidence_or_rights_no_longer_current")
        draft_id = uuid4().hex
        atomic_write(root / "drafts" / (draft_id + ".json"),
                     {"status": "DRAFT FOR HUMAN REVIEW", "bindings": list(ids)})
    return draft_id


def draft_queue(root: Path) -> tuple[str, ...]:
    folder = private_dir(root / "drafts")
    return tuple(sorted(path.stem for path in folder.glob("*.json")
                        if re.fullmatch(r"[a-f0-9]{32}", path.stem) and private_file(path)))


def render_draft(root: Path, selected: Config, draft_id: str, output: Path) -> int:
    if re.fullmatch(r"[a-f0-9]{32}", draft_id) is None:
        raise ValueError("invalid_draft_id")
    record = _draft(json_private(root / "drafts" / (draft_id + ".json")))
    return citations(root, selected, record, output, quote=True)


def _draft(raw: object) -> tuple[str, ...]:
    record = keys(raw, "status bindings")
    if record["status"] != "DRAFT FOR HUMAN REVIEW":
        raise ValueError("invalid_draft_marker")
    return catalog(record["bindings"])


def _sqlite_backup(src: Path, dest: Path) -> None:
    fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(_open(src)) as source, closing(sqlite3.connect(dest)) as target:
        _identity(source, application_id=APPLICATION_ID)
        source.backup(target)
        _identity(target, application_id=APPLICATION_ID)
    with dest.open("rb") as stream:
        os.fsync(stream.fileno())


def _verify_export(path: Path, expected_digest: str) -> None:
    private_file(path)
    if any((path.parent / (path.name + suffix)).exists() or (path.parent / (path.name + suffix)).is_symlink()
           for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("journal_export_must_be_closed")
    if file_digest(path) != digest_value(expected_digest):
        raise ValueError("journal_export_digest_mismatch")


def backup(root: Path, destination: Path) -> str:
    if quarantined(root):
        raise PermissionError("restored_workstation_requires_reconciliation")
    private_dir(destination.parent)
    destination.mkdir(mode=0o700, exist_ok=False)
    atomic_write(destination / "config.json", json_private(root / "config.json"))
    atomic_write(destination / "catalog.json", list(catalog(json_private(root / "catalog.json"))))
    drafts = {item: json_private(root / "drafts" / (item + ".json")) for item in draft_queue(root)}
    for data in drafts.values():
        _draft(data)
    atomic_write(destination / "drafts.json", drafts)
    _sqlite_backup(root / "journal" / "decisions.sqlite3", destination / "decisions.sqlite3")
    inventory = {name: file_digest(destination / name) for name in BACKUP_NAMES}
    completion = destination / "manifest.json"
    atomic_write(completion, {"schema": 1, "files": inventory})
    sync_directory(destination.parent)
    return file_digest(completion)


def restore(archive: Path, root: Path, expected_digest: str) -> None:
    private_dir(archive)
    private_dir(root.parent)
    completion = private_file(archive / "manifest.json")
    if file_digest(completion) != digest_value(expected_digest):
        raise ValueError("backup_manifest_mismatch")
    manifest = keys(json_private(completion), "schema files")
    if type(manifest["schema"]) is not int or manifest["schema"] != 1 or manifest["files"].keys() != set(BACKUP_NAMES):
        raise ValueError("invalid_backup_manifest")
    for name in BACKUP_NAMES:
        if file_digest(private_file(archive / name)) != digest_value(manifest["files"][name]):
            raise ValueError("backup_file_mismatch")
    raw = json_private(archive / "config.json")
    config(raw)
    saved_catalog = catalog(json_private(archive / "catalog.json"))
    drafts = json_private(archive / "drafts.json")
    if type(drafts) is not dict or len(drafts) > CATALOG_LIMIT:
        raise ValueError("invalid_backup_drafts")
    for draft_id, record in drafts.items():
        if re.fullmatch(r"[a-f0-9]{32}", draft_id) is None:
            raise ValueError("invalid_draft_id")
        _draft(record)
    root.mkdir(mode=0o700, exist_ok=False)
    # First durable marker. A restored snapshot must never revive revoked rights.
    atomic_write(root / "quarantine.json", {"backup_manifest_sha256": expected_digest})
    create_private(root / "journal")
    create_private(root / "drafts")
    _sqlite_backup(archive / "decisions.sqlite3", root / "journal" / "decisions.sqlite3")
    for draft_id, record in drafts.items():
        atomic_write(root / "drafts" / (draft_id + ".json"), record)
    atomic_write(root / "catalog.json", list(saved_catalog))
    atomic_write(root / "config.json", raw)
    sync_directory(root.parent)


def reconcile(root: Path, current: Path, expected_digest: str) -> None:
    if not quarantined(root):
        raise ValueError("restored_quarantine_required")
    private_file(current)
    live = root / "journal" / "decisions.sqlite3"
    private_file(live)
    if current.resolve() == live.resolve():
        raise ValueError("independent_authoritative_journal_required")
    # Require a closed, checkpointed authoritative export, pinned by an independent receipt.
    _verify_export(current, expected_digest)
    with tempfile.TemporaryDirectory(prefix=".reconcile-", dir=private_dir(live.parent)) as folder:
        following = Path(folder) / "decisions.sqlite3"
        _sqlite_backup(current, following)
        _verify_export(current, expected_digest)
        with closing(_open(live)) as older, closing(_open(following)) as newer:
            query = "SELECT sequence,kind,key,subject,actor,at,data FROM events ORDER BY sequence"
            expected_events = older.execute(query)
            current_events = iter(newer.execute(query))
            if any(event != next(current_events, None) for event in expected_events):
                raise ValueError("current_authority_is_not_a_continuation")
            old_clock = older.execute("SELECT last_seen FROM clock").fetchone()
            new_clock = newer.execute("SELECT last_seen FROM clock").fetchone()
            if old_clock and (not new_clock or new_clock < old_clock):
                raise ValueError("authority_clock_regressed")
        following.replace(live)
        sync_directory(live.parent)
    (root / "quarantine.json").unlink()
    sync_directory(root)
