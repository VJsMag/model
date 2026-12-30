"""Private, append-only SQLite storage for the evidence and rights journal."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
from typing import Any

from .rights import aware

APPLICATION_ID = 0x564A534D


def _encode_date(value: object) -> str:
    if isinstance(value, datetime):
        aware(value)
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
    if type(value) is date:
        return value.isoformat()
    raise TypeError("unsupported_journal_value")


def encode(value: object) -> str:
    return json.dumps(value, default=_encode_date, sort_keys=True, ensure_ascii=False, allow_nan=False)


@dataclass(frozen=True)
class Entry:
    sequence: int
    kind: str
    key: str
    subject: str
    actor: str
    at: str
    data: dict[str, Any]


def _private_path(path: Path, *, directory: bool) -> None:
    mode = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not expected(mode.st_mode) or mode.st_uid != os.geteuid()
        or mode.st_mode & 0o077 or (not directory and mode.st_nlink != 1)
    ):
        raise ValueError("private_owner_only_storage_required")


def _database(root: Path) -> Path:
    resolved = root.resolve()
    for parent in (resolved, *resolved.parents):
        marker = parent / ".git"
        if marker.is_file() or marker.is_symlink() or (marker / "HEAD").exists():
            raise ValueError("journal_must_be_outside_git")
        if (parent / "HEAD").is_file() and (parent / "objects").is_dir():
            raise ValueError("journal_must_be_outside_git")
    root.mkdir(mode=0o700, exist_ok=True)
    _private_path(root, directory=True)
    path = resolved / "decisions.sqlite3"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    _private_path(path, directory=False)
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = path.with_name(path.name + suffix)
        try:
            _private_path(sidecar, directory=False)
        except FileNotFoundError:
            pass
    return path


class Store:
    def __init__(self, root: Path) -> None:
        self.db = sqlite3.connect(_database(root), isolation_level=None, timeout=5)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("BEGIN IMMEDIATE")
            application_id = self.db.execute("PRAGMA application_id").fetchone()[0]
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            empty = self.db.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone() is None
            if (application_id, version) != (APPLICATION_ID, 1) and not (
                (application_id, version) == (0, 0) and empty
            ):
                raise ValueError("unsupported_journal_format")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY,
                    kind TEXT NOT NULL, key TEXT NOT NULL, subject TEXT NOT NULL,
                    actor TEXT NOT NULL, at TEXT NOT NULL, data TEXT NOT NULL,
                    UNIQUE (kind, key)
                )
            """)
            self.db.execute("CREATE INDEX IF NOT EXISTS event_subject ON events(kind, subject, sequence)")
            self.db.execute("""
                CREATE TRIGGER IF NOT EXISTS keep_events_on_update BEFORE UPDATE ON events
                BEGIN SELECT RAISE(ABORT, 'immutable_event'); END
            """)
            self.db.execute("""
                CREATE TRIGGER IF NOT EXISTS keep_events_on_delete BEFORE DELETE ON events
                BEGIN SELECT RAISE(ABORT, 'immutable_event'); END
            """)
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS clock (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    last_seen TEXT NOT NULL
                )
            """)
            self.db.execute(f"PRAGMA application_id={APPLICATION_ID}")
            self.db.execute("PRAGMA user_version=1")
            self.db.execute("COMMIT")
        except Exception:
            self.db.close()
            raise

    @contextmanager
    def transaction(self, when: datetime) -> Iterator[datetime]:
        aware(when)
        stamp = _encode_date(when)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("""
                INSERT INTO clock VALUES (1, ?)
                ON CONFLICT(singleton) DO UPDATE SET last_seen = MAX(last_seen, excluded.last_seen)
            """, (stamp,))
            stamp = self.db.execute("SELECT last_seen FROM clock WHERE singleton=1").fetchone()[0]
            yield datetime.fromisoformat(stamp)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    @staticmethod
    def _entry(row: sqlite3.Row) -> Entry:
        return Entry(
            row["sequence"], row["kind"], row["key"], row["subject"], row["actor"], row["at"],
            json.loads(row["data"]),
        )

    def get(self, kind: str, key: str) -> Entry | None:
        row = self.db.execute("SELECT * FROM events WHERE kind=? AND key=?", (kind, key)).fetchone()
        return self._entry(row) if row is not None else None

    def latest(self, kind: str, subject: str) -> Entry | None:
        row = self.db.execute("""
            SELECT * FROM events WHERE kind=? AND subject=? ORDER BY sequence DESC LIMIT 1
        """, (kind, subject)).fetchone()
        return self._entry(row) if row is not None else None

    def entries(self, kind: str, subject: str | None = None) -> tuple[Entry, ...]:
        if subject is None:
            rows = self.db.execute("SELECT * FROM events WHERE kind=? ORDER BY sequence", (kind,))
        else:
            rows = self.db.execute("""
                SELECT * FROM events WHERE kind=? AND subject=? ORDER BY sequence
            """, (kind, subject))
        return tuple(self._entry(row) for row in rows)

    def history(self, after: int, limit: int) -> tuple[Entry, ...]:
        return tuple(self._entry(row) for row in self.db.execute("""
            SELECT * FROM events WHERE sequence>? ORDER BY sequence LIMIT ?
        """, (after, limit)))

    def append(self, kind: str, key: str, subject: str, actor: str,
               when: datetime, data: dict[str, Any]) -> None:
        body = encode(data)
        prior = self.get(kind, key)
        if prior is not None:
            if (subject, actor, body) != (prior.subject, prior.actor, encode(prior.data)):
                raise ValueError("immutable_key")
            return
        self.db.execute("""
            INSERT INTO events (kind, key, subject, actor, at, data) VALUES (?, ?, ?, ?, ?, ?)
        """, (kind, key, subject, actor, _encode_date(when), body))
