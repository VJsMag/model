"""Private, bounded byte intake and isolated local media/model processes."""

import os
from pathlib import Path, PurePosixPath
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from functools import lru_cache
from hashlib import sha256

from .media_types import MAX_ASSET_BYTES


def private_root(path: Path) -> Path:
    root = path.resolve(strict=True)
    metadata = root.stat()
    if (path.is_symlink() or not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o077):
        raise ValueError("private_media_directory_required")
    for parent in (root, *root.parents):
        marker = parent / ".git"
        if marker.is_file() or marker.is_symlink() or (marker / "HEAD").exists():
            raise ValueError("media_directory_must_be_outside_git")
    return root


def read_attachment(root: Path, relative: str, expected: str) -> bytes:
    candidate = PurePosixPath(relative)
    if (candidate.is_absolute() or not candidate.parts or any(part in {"..", ".", ""} for part in relative.split("/"))
            or "\\" in relative or "\x00" in relative or len(candidate.parts) > 16):
        raise ValueError("invalid_local_media_path")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(private_root(root), os.O_RDONLY | flags)
    try:
        for folder in candidate.parts[:-1]:
            child = os.open(folder, os.O_RDONLY | flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(candidate.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 1 <= info.st_size <= MAX_ASSET_BYTES:
                raise ValueError("unsupported_local_media_file")
            raw = stream.read(MAX_ASSET_BYTES + 1)
    finally:
        os.close(directory)
    if len(raw) != info.st_size or sha256(raw).hexdigest() != expected:
        raise ValueError("media_fingerprint_mismatch")
    return raw


class IsolationUnavailable(ValueError):
    pass


@lru_cache(maxsize=1)
def _sandbox() -> tuple[str, ...]:
    bwrap = shutil.which("bwrap")
    if sys.platform != "linux" or bwrap is None or not Path("/usr/bin/prlimit").is_file():
        raise IsolationUnavailable("local_media_isolation_unavailable")
    command = [
        bwrap, "--unshare-all", "--die-with-parent", "--clearenv", "--ro-bind", "/usr", "/usr",
        "--dev", "/dev", "--tmpfs", "/tmp", "--chdir", "/tmp",
        "--setenv", "LANG", "C.UTF-8", "--setenv", "HOME", "/tmp",
    ]
    for name in ("/lib", "/lib64", "/bin"):
        path = Path(name)
        if path.is_symlink():
            command.extend(("--symlink", os.readlink(path), name))
        elif path.is_dir():
            command.extend(("--ro-bind", name, name))
    if Path("/etc/ld.so.cache").exists():
        command.extend(("--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache"))
    try:
        check = subprocess.run([*command, "/usr/bin/true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, env={}, timeout=5)
    except (OSError, subprocess.SubprocessError):
        raise IsolationUnavailable("local_media_isolation_unavailable") from None
    if check.returncode:
        raise IsolationUnavailable("local_media_isolation_unavailable")
    return tuple(command)


def isolated_process(
    command: tuple[str, ...], raw: bytes, cap: int, *, mounts: tuple[tuple[Path, str], ...] = (),
) -> bytes:
    sandbox = list(_sandbox())
    for source, target in mounts:
        sandbox.extend(("--ro-bind", str(source), target))
    argv = [*sandbox, "/usr/bin/prlimit", "--as=2147483648", "--cpu=15", f"--fsize={cap}",
            "--nofile=64", "--core=0", "--", *command]
    try:
        with tempfile.TemporaryFile(dir="/tmp") as output, subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL, env={}, start_new_session=True,
        ) as child:
            try:
                child.communicate(raw, timeout=20)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
                raise ValueError("local_media_timeout") from None
            if child.returncode:
                raise ValueError("local_media_tool_failed")
            output.seek(0)
            result = output.read(cap + 1)
    except OSError:
        raise ValueError("local_media_process_unavailable") from None
    if len(result) > cap:
        raise ValueError("local_media_output_limit")
    return result
