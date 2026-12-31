"""Build or install a content-pinned workstation bundle without network access."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any

UV_VERSION = "0.13.9"
RUST_VERSION = "1.75.0"
EPOCH = "1767225600"


def _environment() -> dict[str, str]:
    inherited = {key: os.environ[key] for key in ("PATH", "HOME", "CARGO_HOME", "RUSTUP_HOME", "UV_CACHE_DIR",
                                                  "TMPDIR", "SDKROOT", "DEVELOPER_DIR") if key in os.environ}
    return {**inherited, "UV_OFFLINE": "1", "UV_PYTHON_DOWNLOADS": "never", "UV_NO_CONFIG": "1",
            "CARGO_NET_OFFLINE": "true", "SOURCE_DATE_EPOCH": EPOCH, "PYTHONHASHSEED": "0", "TZ": "UTC", "LC_ALL": "C"}


def _run(*argv: str, env: dict[str, str] | None = None, cwd: Path | None = None) -> str:
    output = subprocess.run(argv, cwd=cwd, env=env or _environment(), check=True,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=360)
    return output.stdout.strip()


def _hash(path: Path) -> str:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("regular_bundle_file_required")
        checksum = sha256()
        for block in iter(lambda: stream.read(1024**2), b""):
            checksum.update(block)
    return checksum.hexdigest()


def _json(path: Path) -> dict[str, Any]:
    def unique(pairs: list[tuple]) -> dict[str, Any]:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate_manifest_fields")
        return result

    # Reject large inputs before reading or hashing them as manifest metadata.
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 16_384:
        raise ValueError("invalid_manifest_file")
    result = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    if type(result) is not dict:
        raise ValueError("invalid_manifest")
    return result


def _write(path: Path, payload: str, mode: int = 0o600) -> None:
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def _host() -> str:
    os_name, arch = platform.system(), platform.machine().lower()
    if os_name == "Darwin" and arch == "arm64":
        return "macos-arm64"
    if os_name == "Linux" and arch in {"x86_64", "aarch64"}:
        return "linux-" + arch
    raise ValueError("unsupported_bundle_host")


def _toolchain(*, build: bool) -> None:
    if sys.version_info[:2] != (3, 12) or _run("uv", "--version").split()[:2] != ["uv", UV_VERSION]:
        raise ValueError("python_or_uv_version_mismatch")
    if build and _run("rustc", "--version").split()[:2] != ["rustc", RUST_VERSION]:
        raise ValueError("rust_version_mismatch")


def _target(path: Path) -> Path:
    if path.name in {"", ".", ".."} or path.is_symlink():
        raise ValueError("unsafe_destination")
    parent = path.parent
    info = parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("owner_only_parent_required")
    root = parent.resolve()
    for folder in (root, *root.parents):
        marker = folder / ".git"
        if marker.is_file() or marker.is_symlink() or (marker / "HEAD").exists():
            raise ValueError("destination_must_be_outside_git")
        if (folder / "HEAD").is_file() and (folder / "objects").is_dir():
            raise ValueError("destination_must_be_outside_git")
    return root / path.name


def build(repo: Path, destination: Path) -> str:
    _toolchain(build=True)
    repo = repo.resolve(strict=True)
    target = _target(destination)
    if target.exists() or _run("git", "status", "--porcelain", "--untracked-files=no", cwd=repo):
        raise ValueError("clean_source_and_fresh_destination_required")
    revision = _run("git", "rev-parse", "HEAD", cwd=repo)
    if re.fullmatch(r"[a-f0-9]{40}", revision) is None:
        raise ValueError("source_commit_required")
    with tempfile.TemporaryDirectory(prefix=".workstation-build-", dir=target.parent) as scratch:
        temp = Path(scratch)
        bundle = temp / "bundle"
        bundle.mkdir(mode=0o700)
        _run("uv", "lock", "--check", cwd=repo)
        wheelhouse = temp / "wheels"
        _run("uv", "build", "--no-build-isolation", "--wheel", "--out-dir", str(wheelhouse), cwd=repo)
        built_wheel, = wheelhouse.glob("vjsmag-*-py3-none-any.whl")
        wheel = bundle / built_wheel.name
        built_wheel.rename(wheel)
        cargo_target = temp / "target"
        env = {**_environment(), "CARGO_TARGET_DIR": str(cargo_target),
               "CARGO_ENCODED_RUSTFLAGS": f"--remap-path-prefix={repo}=vjsmag"}
        _run("cargo", "build", "--release", "--offline", "--locked", "--manifest-path", str(repo / "native/Cargo.toml"),
             "--bin", "vjsmag-bounded-text", cwd=repo, env=env)
        binary = bundle / "vjsmag-bounded-text"
        shutil.copyfile(cargo_target / "release" / binary.name, binary)
        binary.chmod(0o700)
        _run(str(binary), "--self-test")
        installer = bundle / "workstation_bundle.py"
        shutil.copyfile(repo / "tools/workstation_bundle.py", installer)
        entries = {item.name: _hash(item) for item in (wheel, binary, installer)}
        manifest = bundle / "manifest.json"
        _write(manifest, json.dumps({"schema": 1, "source_sha": revision, "target": _host(), "files": entries,
                                     "uv": UV_VERSION, "rust": RUST_VERSION, "epoch": int(EPOCH)}, sort_keys=True) + "\n")
        digest = _hash(manifest)
        _publish(bundle, target)
    return digest


def _publish(source: Path, destination: Path) -> None:
    # Parent is owner-only. Directory locking also covers competing installers from this tool.
    import fcntl

    fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if destination.exists() or destination.is_symlink():
            raise ValueError("destination_already_present")
        source.rename(destination)
        try:
            os.fsync(fd)
        except OSError as exc:
            import errno

            if exc.errno not in {errno.EINVAL, errno.ENOTSUP}:
                raise
    finally:
        os.close(fd)


def _verify(bundle: Path, expected_digest: str) -> tuple[dict[str, Any], Path]:
    if not stat.S_ISDIR(bundle.lstat().st_mode):
        raise ValueError("bundle_directory_required")
    manifest = bundle / "manifest.json"
    obj = _json(manifest)
    if (re.fullmatch(r"[a-f0-9]{64}", expected_digest) is None or _hash(manifest) != expected_digest
            or set(obj) != {"schema", "source_sha", "target", "files", "epoch", "uv", "rust"}
            or type(obj["schema"]) is not int or obj["schema"] != 1 or obj["target"] != _host()
            or obj["uv"] != UV_VERSION or obj["rust"] != RUST_VERSION or obj["epoch"] != int(EPOCH)
            or re.fullmatch(r"[a-f0-9]{40}", obj["source_sha"]) is None or type(obj["files"]) is not dict):
        raise ValueError("bundle_commitment_or_target_mismatch")
    names = set(obj["files"])
    wheels = names - {"vjsmag-bounded-text", "workstation_bundle.py"}
    if (len(wheels) != 1 or not {"vjsmag-bounded-text", "workstation_bundle.py"} <= names
            or names | {"manifest.json"} != {path.name for path in bundle.iterdir()}):
        raise ValueError("unexpected_bundle_inventory")
    wheel_name, = wheels
    if not re.fullmatch(r"vjsmag-[0-9A-Za-z.]+-py3-none-any\.whl", wheel_name):
        raise ValueError("invalid_workstation_wheel")
    for name in sorted(names):
        if _hash(bundle / name) != obj["files"][name]:
            raise ValueError("bundle_hash_mismatch")
    return obj, bundle / wheel_name


def _launcher(native_digest: str) -> str:
    return f"""from hashlib import sha256
from pathlib import Path
import sys

root = Path(__file__).resolve().parent
native = root / 'vjsmag-bounded-text'
try:
    with native.open('rb') as binary:
        checksum = sha256()
        for block in iter(lambda: binary.read(1048576), b''):
            checksum.update(block)
    verified = checksum.hexdigest() == {native_digest!r}
except OSError:
    verified = False
if not verified:
    print('{{"error":"installed_native_digest_mismatch"}}', file=sys.stderr)
    raise SystemExit(4)
sys.path.insert(0, str(root / 'site'))
from vjsmag.workstation import main

raise SystemExit(main(native=native))
"""


def install(bundle: Path, destination: Path, expected_digest: str) -> str:
    _toolchain(build=False)
    target = _target(destination)
    manifest, wheel = _verify(bundle, expected_digest)
    python = str(Path(sys.executable).resolve())
    with tempfile.TemporaryDirectory(prefix=".workstation-install-", dir=target.parent) as scratch:
        staging = Path(scratch)
        pinned_wheel = staging / wheel.name
        shutil.copyfile(wheel, pinned_wheel)
        binary = staging / "vjsmag-bounded-text"
        shutil.copyfile(bundle / binary.name, binary)
        if _hash(pinned_wheel) != manifest["files"][wheel.name] or _hash(binary) != manifest["files"][binary.name]:
            raise ValueError("bundle_changed_during_install")
        binary.chmod(0o700)
        _run(str(binary), "--self-test")
        _run("uv", "pip", "install", "--offline", "--no-index", "--no-cache", "--no-deps", "--python", python,
             "--target", str(staging / "site"), str(pinned_wheel))
        pinned_wheel.unlink()
        _run(python, "-I", "-B", "-c",
             "import sqlite3,sys; sys.path.insert(0,sys.argv[1]); import vjsmag.workstation; "
             "db=sqlite3.connect(':memory:'); db.execute('CREATE VIRTUAL TABLE f USING fts5(body)')",
             str(staging / "site"))
        _write(staging / "launch.py", _launcher(manifest["files"][binary.name]))
        _write(staging / "vjsmag-workstation", "#!/bin/sh\nset -eu\n"
               'prefix=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
               f'exec {shlex.quote(python)} -I -B "$prefix/launch.py" "$@"\n', 0o700)
        _write(staging / "receipt.json", json.dumps({"bundle_sha256": expected_digest,
                                                     "source_sha": manifest["source_sha"], "target": manifest["target"]},
                                                    sort_keys=True) + "\n")
        _publish(staging, target)
    return manifest["source_sha"]


def main(argv: list[str] | None = None) -> int:
    top = argparse.ArgumentParser(description=__doc__)
    commands = top.add_subparsers(dest="command", required=True)
    compile_step = commands.add_parser("build")
    compile_step.add_argument("--repo", type=Path, default=Path.cwd())
    compile_step.add_argument("--output", type=Path, required=True)
    provision = commands.add_parser("install")
    provision.add_argument("--bundle", type=Path, required=True)
    provision.add_argument("--prefix", type=Path, required=True)
    provision.add_argument("--manifest-sha256", required=True)
    args = top.parse_args(argv)
    try:
        if args.command == "build":
            result = {"manifest_sha256": build(args.repo, args.output)}
        else:
            result = {"installed_source_sha": install(args.bundle, args.prefix, args.manifest_sha256)}
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, UnicodeError, KeyError, TypeError, RecursionError, subprocess.SubprocessError):
        print('{"error":"offline_bundle_build_or_install_failed"}', file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
