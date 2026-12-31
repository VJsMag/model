"""Owner-only paths, atomic writes, and configuration for local workstation state."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any

from .decision_journal import ReviewerRole
from .rights import RightsScope, Use

MAX_JSON = 2 * 1024**2
PROFILES = {"apple-silicon": {"none", "llama.cpp", "mlx"}, "linux-cpu": {"none", "llama.cpp"},
            "linux-nvidia": {"none", "llama.cpp"}}


def keys(value: Any, required: str) -> dict[str, Any]:
    if type(value) is not dict or set(value) != set(required.split()):
        raise ValueError("invalid_fields")
    return value


def scalar(value: Any, limit: int = 128) -> str:
    if (type(value) is not str or not value.strip() or len(value.encode()) > limit
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError("invalid_string")
    return value


def digest_value(value: Any) -> str:
    if type(value) is not str or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ValueError("invalid_sha256")
    return value


def unique(pairs: list[tuple]) -> dict:
    item = dict(pairs)
    if len(item) != len(pairs):
        raise ValueError("duplicate_json_keys")
    return item


def encode(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode() + b"\n"


def _outside_git(path: Path) -> Path:
    resolved = path.resolve()
    for folder in (resolved, *resolved.parents):
        marker = folder / ".git"
        if marker.is_file() or marker.is_symlink() or (marker / "HEAD").exists():
            raise ValueError("outside_git_required")
        if (folder / "HEAD").is_file() and (folder / "objects").is_dir():
            raise ValueError("outside_git_required")
    return resolved


def private_dir(path: Path) -> Path:
    resolved = _outside_git(path)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("private_directory_required")
    return resolved


def create_private(path: Path) -> Path:
    _outside_git(path)
    path.mkdir(mode=0o700, exist_ok=True)
    return private_dir(path)


def private_file(path: Path) -> Path:
    private_dir(path.parent)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError("private_file_required")
    return path


def read_private(path: Path, limit: int = MAX_JSON) -> bytes:
    private_file(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("local_file_limit")
    return raw


def json_private(path: Path) -> Any:
    return json.loads(read_private(path), object_pairs_hook=unique)


def file_digest(path: Path) -> str:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("regular_file_required")
        return sha256_file(stream)


def sha256_file(stream: Any) -> str:
    checksum = sha256()
    for block in iter(lambda: stream.read(1024**2), b""):
        checksum.update(block)
    return checksum.hexdigest()


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        # macOS does not support fsync on a directory on some volumes.
        try:
            os.fsync(fd)
        except OSError as exc:
            import errno

            if exc.errno not in {errno.EINVAL, errno.ENOTSUP}:
                raise
    finally:
        os.close(fd)


def atomic_write(path: Path, value: object, *, replace: bool = False) -> None:
    folder = private_dir(path.parent)
    fd, name = tempfile.mkstemp(prefix=".workstation-", dir=folder)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encode(value))
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            if path.exists() or path.is_symlink():
                private_file(path)
            temp.replace(path)
        else:
            os.link(temp, path, follow_symlinks=False)
        sync_directory(folder)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def locked(root: Path) -> Iterator[None]:
    path = private_dir(root) / ".operator.lock"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        private_file(path)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Config:
    profile: str
    operator: str
    reviewers: dict[str, frozenset[ReviewerRole]]
    purpose: str
    territory: str
    article: str | None
    status_port: int

    def scope(self, use: Use) -> RightsScope:
        return RightsScope(use, self.territory, "local-workstation", self.purpose, self.article)


def config(raw: Any) -> Config:
    obj = keys(raw, "schema profile operator reviewers purpose territory article status_port")
    if type(obj["schema"]) is not int or obj["schema"] != 1 or obj["profile"] not in PROFILES:
        raise ValueError("unsupported_workstation_profile")
    if type(obj["reviewers"]) is not dict or not 1 <= len(obj["reviewers"]) <= 64:
        raise ValueError("invalid_reviewer_roster")
    for roles in obj["reviewers"].values():
        if type(roles) is not list or not 1 <= len(roles) <= len(ReviewerRole) or len(set(roles)) != len(roles):
            raise ValueError("invalid_reviewer_roles")
    roster = {scalar(actor): frozenset(ReviewerRole(role) for role in roles) for actor, roles in obj["reviewers"].items()}
    operator = scalar(obj["operator"])
    port = obj["status_port"]
    if operator not in roster or type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("invalid_operator_or_port")
    selected = Config(obj["profile"], operator, roster, scalar(obj["purpose"]),
                      scalar(obj["territory"]), scalar(obj["article"]) if obj["article"] is not None else None, port)
    selected.scope(Use.VIEW)
    return selected
