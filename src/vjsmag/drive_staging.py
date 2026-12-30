"""Private, resumable Drive staging. This layer has no evidence admission API."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
from typing import Protocol

from .drive import Item
from .drive_api import CONTENT_MIMES, FOLDER, DriveChanged, DriveUnavailable, valid_id
from .drive_isolation import IsolationUnavailable, extract_isolated, sandbox_command

MAX_PAGES = 1000
MAX_ITEMS = 10000
MAX_DEPTH = 64
APPLICATION_ID = 1447719751
Extractor = Callable[[str, bytes, Path], dict]


class ScopedDrive(Protocol):
    root: str

    def verify_root(self) -> None: ...
    def list_scoped(self, chain: tuple[str, ...], page_token: str | None) -> tuple[list[Item], str | None]: ...
    def check_scoped(self, chain: tuple[str, ...], item: Item) -> None: ...
    def read_scoped(self, chain: tuple[str, ...], item: Item) -> bytes: ...


def _label(value: str) -> None:
    if type(value) is not str or not value.strip() or len(value) > 128 or not value.isprintable():
        raise ValueError("invalid_manifest")


@dataclass(frozen=True)
class Approval:
    item_id: str
    revision: str
    staging_proof: str

    def __post_init__(self) -> None:
        if not valid_id(self.item_id):
            raise ValueError("invalid_manifest")
        _label(self.revision)
        _label(self.staging_proof)


@dataclass(frozen=True)
class Expected:
    item_id: str | None
    wave: str
    role: str
    kind: str
    origin: str
    declared_author: str | None = None
    source_class: str | None = None
    note: str | None = None

    def __post_init__(self) -> None:
        if self.item_id is not None and not valid_id(self.item_id):
            raise ValueError("invalid_manifest")
        for value in (self.wave, self.role, self.kind, self.origin):
            _label(value)
        for optional in (self.declared_author, self.source_class, self.note):
            if optional is not None:
                _label(optional)


@dataclass(frozen=True)
class External:
    wave: str
    role: str
    kind: str
    reported_rows: int = 0

    def __post_init__(self) -> None:
        for value in (self.wave, self.role, self.kind):
            _label(value)
        if type(self.reported_rows) is not int or not 0 <= self.reported_rows <= 100_000:
            raise ValueError("invalid_manifest")


@dataclass(frozen=True)
class Manifest:
    approvals: tuple[Approval, ...] = ()
    expected: tuple[Expected, ...] = ()
    external: tuple[External, ...] = ()

    def __post_init__(self) -> None:
        approved = {(row.item_id, row.revision) for row in self.approvals}
        expected = [row.item_id for row in self.expected if row.item_id is not None]
        if len(approved) != len(self.approvals) or len(set(expected)) != len(expected):
            raise ValueError("duplicate_manifest_entry")


def _outside_git(path: Path) -> Path:
    resolved = path.resolve()
    for parent in (resolved, *resolved.parents):
        marker = parent / ".git"
        if marker.is_file() or marker.is_symlink() or (marker / "HEAD").exists():
            raise ValueError("private_storage_must_be_outside_git")
        if (parent / "HEAD").is_file() and (parent / "objects").is_dir():
            raise ValueError("private_storage_must_be_outside_git")
    return resolved


def _private(path: Path, check: Callable[[int], bool]) -> None:
    info = path.lstat()
    if not check(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("owner_only_storage_required")
    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        raise ValueError("owner_only_storage_required")


def load_manifest(path: Path) -> Manifest:
    _outside_git(path)
    _private(path, stat.S_ISREG)
    try:
        with path.open("rb") as stream:
            raw = stream.read(1_048_577)
        if len(raw) > 1_048_576:
            raise ValueError("manifest_limit")
        data = json.loads(raw)
        if type(data) is not dict or set(data) - {"approvals", "expected", "external"}:
            raise ValueError("invalid_manifest")
        return Manifest(
            tuple(Approval(**row) for row in data.get("approvals", [])),
            tuple(Expected(**row) for row in data.get("expected", [])),
            tuple(External(**row) for row in data.get("external", [])),
        )
    except (TypeError, ValueError, RecursionError):
        raise ValueError("invalid_manifest") from None


def _encode(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _open_private(path: Path) -> int:
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        _private(path, stat.S_ISREG)
    except BaseException:
        os.close(fd)
        raise
    return fd


class Staging:
    def __init__(self, path: Path, root: str, *, extractor: Extractor = extract_isolated) -> None:
        if not valid_id(root):
            raise ValueError("invalid_drive_root")
        self.path = _outside_git(path)
        path.mkdir(mode=0o700, exist_ok=True)
        _private(path, stat.S_ISDIR)
        self.root = root
        self.extractor = extractor
        lock = _open_private(self.path / "staging.lock")
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("staging_busy") from None
            database = self.path / "drive-stage.sqlite3"
            os.close(_open_private(database))
            for suffix in ("-journal", "-wal", "-shm"):
                sidecar = database.with_name(database.name + suffix)
                if sidecar.exists() or sidecar.is_symlink():
                    _private(sidecar, stat.S_ISREG)
            self.db = sqlite3.connect(database)
            try:
                self.db.row_factory = sqlite3.Row
                self._initialize()
            except BaseException:
                self.db.close()
                raise
        except BaseException:
            os.close(lock)
            raise
        self._lock = lock

    def _initialize(self) -> None:
        app_id = self.db.execute("PRAGMA application_id").fetchone()[0]
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if (app_id, version) != (APPLICATION_ID, 1) and (
            (app_id, version) != (0, 0) or self.db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
        ):
            raise ValueError("unsupported_staging_database")
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(f"""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS folders (
                id TEXT PRIMARY KEY, chain TEXT NOT NULL, token TEXT, done INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS pages (
                parent TEXT NOT NULL, token TEXT NOT NULL, PRIMARY KEY (parent, token)
            );
            CREATE TABLE IF NOT EXISTS observed (
                id TEXT PRIMARY KEY, item TEXT NOT NULL, chain TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS current_files (
                id TEXT PRIMARY KEY, item TEXT NOT NULL, chain TEXT NOT NULL, status TEXT NOT NULL,
                digest TEXT, extraction TEXT
            );
            CREATE TABLE IF NOT EXISTS revisions (
                id TEXT NOT NULL, revision TEXT NOT NULL, digest TEXT,
                PRIMARY KEY (id, revision)
            );
            CREATE TABLE IF NOT EXISTS tombstones (
                sequence INTEGER PRIMARY KEY, id TEXT NOT NULL, revision TEXT NOT NULL, reason TEXT NOT NULL
            );
            PRAGMA application_id={APPLICATION_ID};
            PRAGMA user_version=1;
            COMMIT;
        """)
        root = self.db.execute("SELECT value FROM settings WHERE key='root'").fetchone()
        if root is not None and root[0] != self.root:
            raise ValueError("staging_root_mismatch")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO settings VALUES ('root', ?)", (self.root,))

    def __enter__(self) -> Staging:
        return self

    def __exit__(self, *_: object) -> None:
        try:
            self.db.close()
        finally:
            os.close(self._lock)

    def _clear_scan(self) -> None:
        for table in ("folders", "pages", "observed"):
            self.db.execute(f"DELETE FROM {table}")

    @contextmanager
    def _dry_run(self) -> Iterator[None]:
        original = self.db
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        try:
            original.backup(self.db)
            yield
        finally:
            self.db.close()
            self.db = original

    def scan(self, client: ScopedDrive, *, restart: bool = False, dry_run: bool = False) -> dict[str, int]:
        self._root(client)
        if dry_run:
            with self._dry_run():
                return self._scan(client, restart)
        return self._scan(client, restart)

    def _root(self, client: ScopedDrive) -> None:
        if client.root != self.root:
            raise ValueError("staging_root_mismatch")

    def _verify_root(self, client: ScopedDrive) -> None:
        try:
            client.verify_root()
        except DriveChanged as exc:
            if str(exc) == "scope_lost":
                with self.db:
                    rows = self.db.execute(
                        "SELECT item FROM current_files WHERE status != 'withdrawn' ORDER BY id"
                    ).fetchall()
                    for row in rows:
                        self._withdraw(row, "root_scope_lost")
                    self._clear_scan()
                    self.db.execute("INSERT INTO folders (id, chain) VALUES (?, '[]')", (self.root,))
            raise

    def _scan(self, client: ScopedDrive, restart: bool) -> dict[str, int]:
        with self.db:
            if restart:
                self._clear_scan()
            if not self._scan_pending():
                self.db.execute("INSERT INTO folders (id, chain) VALUES (?, '[]')", (self.root,))
        self._verify_root(client)
        while True:
            folder = self.db.execute("SELECT * FROM folders WHERE done=0 ORDER BY rowid LIMIT 1").fetchone()
            if folder is None:
                # A terminal checkpoint is retried if root verification is interrupted.
                self._verify_root(client)
                return self._finish_scan()
            if self.db.execute("SELECT COUNT(*) FROM pages").fetchone()[0] >= MAX_PAGES:
                raise ValueError("inventory_page_limit")
            chain = tuple(json.loads(folder["chain"]))
            current = folder["token"]
            items, following = client.list_scoped(chain, current)
            if type(items) is not list or len(items) > 100 or following is not None and (
                type(following) is not str or not following or len(following) > 4096
            ):
                raise ValueError("invalid_page")
            with self.db:
                self.db.execute("INSERT INTO pages VALUES (?, ?)", (folder["id"], current or ""))
                if following is not None and self.db.execute(
                    "SELECT 1 FROM pages WHERE parent=? AND token=?", (folder["id"], following),
                ).fetchone():
                    raise ValueError("repeated_page")
                for item in items:
                    if (
                        type(item) is not Item or not valid_id(item.id) or item.id == self.root
                        or item.id in chain or item.parent != folder["id"] or not item.revision
                    ):
                        raise ValueError("outside_scope_or_invalid_item")
                    if self.db.execute("SELECT 1 FROM observed WHERE id=?", (item.id,)).fetchone():
                        raise ValueError("duplicate_or_repeated_item")
                    self.db.execute("INSERT INTO observed VALUES (?, ?, ?)", (item.id, _encode(asdict(item)),
                                                                              folder["chain"]))
                    if item.mime == FOLDER and not item.shortcut:
                        if len(chain) >= MAX_DEPTH:
                            raise ValueError("folder_depth_limit")
                        self.db.execute("INSERT INTO folders (id, chain) VALUES (?, ?)",
                                        (item.id, _encode((*chain, item.id))))
                if self.db.execute("SELECT COUNT(*) FROM observed").fetchone()[0] > MAX_ITEMS:
                    raise ValueError("inventory_item_limit")
                self.db.execute("UPDATE folders SET token=?, done=? WHERE id=?",
                                (following, int(following is None), folder["id"]))

    def _finish_scan(self) -> dict[str, int]:
        current = {row["id"]: row for row in self.db.execute("SELECT id,item,chain,status FROM current_files")}
        observed = {row["id"]: row for row in self.db.execute("SELECT * FROM observed")}
        counts = dict(new=0, revised=0, metadata_changed=0, restored=0, withdrawn=0)
        with self.db:
            for file_id, row in observed.items():
                item = Item(**json.loads(row["item"]))
                prior = current.get(file_id)
                state = "pending" if item.mime in CONTENT_MIMES and not item.shortcut else "metadata"
                if state == "pending" and item.can_download is False:
                    state = "restricted"
                self.db.execute("INSERT OR IGNORE INTO revisions(id, revision) VALUES (?, ?)",
                                (file_id, item.revision))
                if prior is None:
                    counts["new"] += 1
                    self.db.execute("INSERT INTO current_files VALUES (?, ?, ?, ?, NULL, NULL)",
                                    (file_id, row["item"], row["chain"], state))
                    continue
                former = Item(**json.loads(prior["item"]))
                if former.revision.isdecimal() and item.revision.isdecimal() and int(item.revision) < int(former.revision):
                    raise ValueError("revision_regressed")
                if state == "restricted" and prior["status"] == "ready":
                    self._withdraw(prior, "content_permission_lost")
                    counts["withdrawn"] += 1
                if (prior["status"] in {"withdrawn", "stale"} or former.revision != item.revision
                        or former.mime != item.mime or (prior["status"] == "restricted") != (state == "restricted")):
                    counts["restored" if prior["status"] == "withdrawn" else "revised"] += 1
                    self.db.execute("""
                        UPDATE current_files SET item=?, chain=?, status=?, digest=NULL, extraction=NULL WHERE id=?
                    """, (row["item"], row["chain"], state, file_id))
                elif (prior["item"], prior["chain"]) != (row["item"], row["chain"]):
                    counts["metadata_changed"] += 1
                    self.db.execute("UPDATE current_files SET item=?, chain=? WHERE id=?",
                                    (row["item"], row["chain"], file_id))
            for file_id in sorted(current.keys() - observed.keys()):
                if current[file_id]["status"] != "withdrawn":
                    self._withdraw(current[file_id], "missing_from_root")
                    counts["withdrawn"] += 1
            self.db.execute("INSERT OR REPLACE INTO settings VALUES ('complete', '1')")
            self.db.execute("DELETE FROM settings WHERE key='recheck_required'")
            self._clear_scan()
        return counts

    def _withdraw(self, row: sqlite3.Row, reason: str) -> None:
        item = Item(**json.loads(row["item"]))
        self.db.execute("INSERT INTO tombstones(id, revision, reason) VALUES (?, ?, ?)",
                        (item.id, item.revision, reason))
        self.db.execute("UPDATE current_files SET status='withdrawn', digest=NULL, extraction=NULL WHERE id=?",
                        (item.id,))

    def _scan_pending(self) -> bool:
        return self.db.execute("SELECT 1 FROM folders LIMIT 1").fetchone() is not None

    def iter_inventory(self) -> Iterator[Item]:
        """Inspect IDs and revisions from the last complete scan in private."""
        if self._scan_pending():
            return
        for row in self.db.execute("SELECT item FROM current_files WHERE status != 'withdrawn' ORDER BY id"):
            yield Item(**json.loads(row["item"]))

    def process(self, client: ScopedDrive, plan: Manifest, *, limit: int = 100) -> dict[str, int]:
        self._root(client)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("invalid_batch_limit")
        allow = {(row.item_id, row.revision) for row in plan.approvals}
        if self._scan_pending() or not self.db.execute(
            "SELECT 1 FROM settings WHERE key='complete'"
        ).fetchone():
            raise ValueError("complete_inventory_required")
        counts = dict(extracted=0, withdrawn=0, stale=0, failed=0)
        # Exact approval applies only to this revision. Dropped approvals clear
        # cached candidate content before attempting any subsequent work.
        rows = self.db.execute("SELECT id,item,chain,status FROM current_files ORDER BY id").fetchall()
        with self.db:
            for row in rows:
                item = Item(**json.loads(row["item"]))
                if row["status"] == "ready" and (item.id, item.revision) not in allow:
                    self.db.execute(
                        "UPDATE current_files SET status='pending', digest=NULL, extraction=NULL WHERE id=?",
                        (item.id,),
                    )
        scoped_rows = [(Item(**json.loads(row["item"])), row) for row in rows]
        scoped_rows = [(item, row) for item, row in scoped_rows if (item.id, item.revision) in allow]
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES ('recheck_required', '1')")
        self._verify_root(client)
        if self.extractor is extract_isolated and any(row["status"] in {"pending", "error"} for _, row in scoped_rows):
            sandbox_command()
        attempted = 0
        for item, row in scoped_rows:
            if row["status"] not in {"pending", "error", "ready"}:
                continue
            chain = tuple(json.loads(row["chain"]))
            try:
                if row["status"] == "ready":
                    client.check_scoped(chain, item)
                    continue
                if attempted >= limit:
                    continue
                attempted += 1
                raw = client.read_scoped(chain, item)
                digest = sha256(raw).hexdigest()
                previous = self.db.execute("SELECT digest FROM revisions WHERE id=? AND revision=?",
                                           (item.id, item.revision)).fetchone()
                if previous is not None and previous[0] is not None and previous[0] != digest:
                    raise DriveChanged("digest_changed")
                extraction_mime = item.mime
                if item.mime == "text/plain":
                    extraction_mime = {".tsv": "text/tab-separated-values", ".csv": "text/csv"}.get(
                        Path(item.title).suffix.lower(), item.mime,
                    )
                extracted = self.extractor(extraction_mime, raw, self.path)
                client.check_scoped(chain, item)
            except IsolationUnavailable:
                raise
            except DriveChanged as exc:
                with self.db:
                    if str(exc) == "scope_lost":
                        self._withdraw(row, "scope_lost")
                        counts["withdrawn"] += 1
                    else:
                        self.db.execute(
                            "UPDATE current_files SET status='stale', digest=NULL, extraction=NULL WHERE id=?",
                            (item.id,),
                        )
                        counts["stale"] += 1
                continue
            except (DriveUnavailable, ValueError):
                with self.db:
                    self.db.execute(
                        "UPDATE current_files SET status='error', digest=NULL, extraction=NULL WHERE id=?",
                        (item.id,),
                    )
                counts["failed"] += 1
                continue
            with self.db:
                self.db.execute("UPDATE revisions SET digest=? WHERE id=? AND revision=?",
                                (digest, item.id, item.revision))
                self.db.execute("UPDATE current_files SET status='ready', digest=?, extraction=? WHERE id=?",
                                (digest, _encode(extracted), item.id))
                counts["extracted"] += 1
        with self.db:
            self.db.execute("DELETE FROM settings WHERE key='recheck_required'")
        return counts

    def _ready(self, plan: Manifest) -> Iterator[tuple[Item, sqlite3.Row]]:
        if self._scan_pending() or self.db.execute("SELECT 1 FROM settings WHERE key='recheck_required'").fetchone():
            return
        allowed = {(approval.item_id, approval.revision) for approval in plan.approvals}
        for row in self.db.execute("SELECT * FROM current_files WHERE status='ready' ORDER BY id"):
            item = Item(**json.loads(row["item"]))
            if (item.id, item.revision) in allowed:
                yield item, row

    def iter_candidates(self, plan: Manifest) -> Iterator[dict]:
        """Private, structured input to a human evidence review. No promotion."""
        expected = {slot.item_id: slot for slot in plan.expected}
        yield from (
            {
                **record, "item_id": item.id, "parent": item.parent, "revision": item.revision,
                "title": item.title, "mime": item.mime, "modified_time": item.modified_time,
                "digest": row["digest"], "extraction_status": "extracted",
                "submission": {key: value for key, value in asdict(expected[item.id]).items() if key != "item_id"}
                if item.id in expected else None,
                "review": "pending", "rights": "unknown", "test_status": "not_executed",
            }
            for item, row in self._ready(plan)
            for record in json.loads(row["extraction"])["records"]
        )

    def candidates(self, plan: Manifest) -> tuple[dict, ...]:
        records: list[dict] = []
        for record in self.iter_candidates(plan):
            if len(records) >= 10000:
                raise ValueError("candidate_view_limit")
            records.append(record)
        return tuple(records)

    def report(self, plan: Manifest) -> dict:
        inventory = {row["id"]: row["status"] for row in self.db.execute("SELECT id,status FROM current_files")}
        in_scope_files = sum(
            not item.shortcut and item.mime != FOLDER for item in (
                Item(**json.loads(row[0])) for row in self.db.execute(
                    "SELECT item FROM current_files WHERE status != 'withdrawn'"
                )
            )
        )
        ready_ids: set[str] = set()
        hashes: Counter[str] = Counter()
        archives: set[str] = set()
        records: Counter[str] = Counter()
        evidence: Counter[str] = Counter()
        register_ids = {row.item_id for row in plan.expected if row.kind == "register"}
        unkeyed = 0
        for item, row in self._ready(plan):
            ready_ids.add(item.id)
            hashes[row["digest"]] += 1
            data = json.loads(row["extraction"])
            archives.update(member["sha256"] for member in data["members"])
            if item.id not in register_ids:
                continue
            for record in data["records"]:
                submitted = record.get("submitted", {})
                record_id = _column(submitted, {"recordid", "candidateid", "entryid"})
                evidence_id = _column(submitted, {"evidenceid", "evidencekey"})
                if record_id:
                    records[record_id] += 1
                else:
                    unkeyed += 1
                if evidence_id:
                    evidence[evidence_id] += 1
        coverage = []
        for slot in plan.expected:
            status = inventory.get(slot.item_id) if slot.item_id is not None else None
            if status == "ready":
                status = "extracted" if slot.item_id in ready_ids else "awaiting_current_approval_or_recheck"
            coverage.append({
                "wave": slot.wave, "role": slot.role, "kind": slot.kind, "origin": slot.origin,
                "source_class": slot.source_class, "note": slot.note, "status": status or "missing_from_inventory",
            })
        return {
            "scan_pending": self._scan_pending(),
            "inventory_complete": self.db.execute("SELECT 1 FROM settings WHERE key='complete'").fetchone() is not None,
            "recheck_required": self.db.execute("SELECT 1 FROM settings WHERE key='recheck_required'").fetchone() is not None,
            "in_scope_files": in_scope_files,
            "inventory_status": dict(sorted(Counter(inventory.values()).items())),
            "approved_extractions": len(ready_ids),
            "registers_extracted": len(ready_ids & register_ids),
            "distinct_record_ids": len(records),
            "duplicate_record_ids": sum(count > 1 for count in records.values()),
            "unkeyed_register_rows": unkeyed,
            "reused_evidence_keys": sum(count > 1 for count in evidence.values()),
            "duplicate_files": sum(count - 1 for count in hashes.values()),
            "archive_loose_matches": len(set(hashes) & archives),
            "tombstones": self.db.execute("SELECT COUNT(*) FROM tombstones").fetchone()[0],
            "external_references": len(plan.external),
            "external_reported_rows": sum(row.reported_rows for row in plan.external if row.kind == "register"),
            "missing_expected": sum(slot.item_id is None or inventory.get(slot.item_id) in {None, "withdrawn"}
                                    for slot in plan.expected),
            "coverage": coverage,
            "external_coverage": [asdict(slot) | {"status": "excluded"} for slot in plan.external],
        }


def _column(submitted: dict[str, str], aliases: set[str]) -> str | None:
    values = {value.strip() for header, value in submitted.items()
              if "".join(c for c in header.casefold() if c.isalnum()) in aliases and value.strip()}
    return next(iter(values)) if len(values) == 1 else None
