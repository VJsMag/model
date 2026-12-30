"""Check indexed files before commit and from the CI checkout."""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath

from vjsmag.contracts import ContractError, relative_parts

MAX_BLOB_BYTES = 1_048_576
MODEL_SUFFIXES = frozenset({
    ".bin", ".ckpt", ".ggml", ".gguf", ".h5", ".joblib", ".npy", ".npz",
    ".onnx", ".pickle", ".pkl", ".pt", ".pth", ".safetensors", ".tflite", ".weights",
})
PRIVATE_NAMES = frozenset({
    "credentials.json", "id_dsa", "id_ecdsa", "id_ed25519", "id_rsa", "service-account.json",
})
SECRET = re.compile(
    rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
    rb"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    rb"|\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b"
    rb"|\b(?:AIza[\w-]{35}|ya29\.[\w.-]{20,}|xox[baprs]-[\w-]{12,})\b"
    rb"|\b[a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"
    rb"|(?im:\b(?:api[_-]?key|client[_-]?secret|access[_-]?token|aws_secret_access_key|password)['\"]?"
    rb"\s*[:=]\s*['\"][^\s'\"]{16,}['\"])"
)


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", "--no-replace-objects", *args])


def violation(mode: bytes, oid: bytes, path: str) -> str | None:
    try:
        parts = tuple(part.casefold() for part in relative_parts(path))
    except ContractError:
        return "unsafe_path"
    if (
        any(0xDC80 <= ord(char) <= 0xDCFF for char in path)
        or ".git" in parts
        or mode not in {b"100644", b"100755"}
    ):
        return "unsafe_path"
    filename = parts[-1]
    if (
        any(part in {"private", "data"} for part in parts[:-1])
        or filename in PRIVATE_NAMES
        or filename.startswith(".env")
        or PurePosixPath(filename).suffix in {".key", ".p12", ".pfx", ".pem"}
    ):
        return "private_file"
    if PurePosixPath(filename).suffix in MODEL_SUFFIXES or ".sqlite" in filename:
        return "model_or_database_file"
    object_id = oid.decode("ascii")
    if int(git("cat-file", "-s", object_id)) > MAX_BLOB_BYTES:
        return "large_file"
    raw = git("cat-file", "blob", object_id)
    if raw.startswith((b"GGUF", b"version https://git-lfs.github.com/spec/v1")):
        return "model_or_lfs_file"
    if SECRET.search(raw):
        return "possible_credential"
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return "binary_file"
    if b"\x00" in raw:
        return "binary_file"
    return None


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    if Path.cwd().resolve() != root:
        print("Run the repository check from the checkout root.", file=sys.stderr)
        return 2
    failed = False
    for entry in git("ls-files", "--stage", "-z").split(b"\0"):
        if not entry:
            continue
        metadata, raw_path = entry.split(b"\t", 1)
        mode, oid, stage = metadata.split()
        path = raw_path.decode("utf-8", errors="surrogateescape")
        if SECRET.search(raw_path):
            print("possible_credential: [redacted path]", file=sys.stderr)
            failed = True
            continue
        code = violation(mode, oid, path) if stage == b"0" else "unmerged_path"
        if code:
            print(f"{code}: {json.dumps(path, ensure_ascii=True)}", file=sys.stderr)
            failed = True

    # Check the index here as well so partial staging cannot hide build dependency drift.
    project = tomllib.loads(git("show", ":pyproject.toml").decode("utf-8"))
    if not set(project["build-system"]["requires"]) <= set(project["dependency-groups"]["dev"]):
        print("unlocked_build_dependency: pyproject.toml", file=sys.stderr)
        failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
