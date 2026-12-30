"""Run private extraction without exposing credentials, working files or networking."""

import json
from functools import lru_cache
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

from .drive_extract import MAX_BYTES, MAX_OUTPUT


class IsolationUnavailable(ValueError):
    pass


@lru_cache(maxsize=1)
def sandbox_command() -> tuple[str, ...]:
    bubblewrap = shutil.which("bwrap")
    if sys.platform != "linux" or bubblewrap is None:
        raise IsolationUnavailable("extractor_isolation_unavailable")
    command = [
        bubblewrap, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--dev", "/dev", "--tmpfs", "/tmp",
        "--setenv", "LANG", "C.UTF-8", "--setenv", "TMPDIR", "/tmp", "--chdir", "/tmp",
    ]
    for name in ("/lib", "/lib64", "/bin"):
        path = Path(name)
        if path.is_symlink():
            command.extend(("--symlink", os.readlink(path), name))
        elif path.is_dir():
            command.extend(("--ro-bind", name, name))
    for name in ("/etc/fonts", "/etc/ld.so.cache"):
        if Path(name).exists():
            command.extend(("--ro-bind", name, name))
    prefix = Path(sys.base_prefix).resolve()
    if not prefix.is_relative_to("/usr"):
        command.extend(("--ro-bind", str(prefix), str(prefix)))
    worker = Path(__file__).with_name("drive_extract.py").resolve()
    command.extend(("--ro-bind", str(worker), "/worker.py"))
    # Exit codes from an identical empty sandbox distinguish a missing runtime
    # capability from a malformed private document.
    try:
        check = subprocess.run(
            [*command, "/usr/bin/true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=5, env={},
        )
    except (OSError, subprocess.SubprocessError):
        raise IsolationUnavailable("extractor_isolation_unavailable") from None
    if check.returncode:
        raise IsolationUnavailable("extractor_isolation_unavailable")
    return tuple(command)


def extract_isolated(mime: str, raw: bytes, stage: Path) -> dict:
    if len(raw) > MAX_BYTES:
        raise ValueError("content_limit")
    binary = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
    command = (*sandbox_command(), str(binary), "-I", "-B", "/worker.py", mime)
    with tempfile.TemporaryFile(dir=stage) as output, subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL,
        env={}, start_new_session=True,
    ) as worker_process:
        try:
            worker_process.communicate(raw, timeout=12)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(worker_process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            worker_process.wait()
            raise ValueError("extraction_timeout") from None
        if worker_process.returncode:
            raise ValueError("extraction_failed")
        output.seek(0)
        encoded = output.read(MAX_OUTPUT + 1)
    if len(encoded) > MAX_OUTPUT:
        raise ValueError("extraction_limit")
    return json.loads(encoded)
