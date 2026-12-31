"""Probe pinned dependency interfaces without committing or merging an open PR."""

from __future__ import annotations

import argparse
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile

from vjsmag.repository import _git

MAIN = "5ef4c8febed4716501114fd59bde7791462506d9"
GATEWAY = "f0302a91e1d83c1d7b1160518010ac213feebaa1"
SPECIALISTS = {
    # These are pinned review inputs. The copied modules never become release source.
    "9b0288eefefd56a1b491458ad95b9a5801d96d20": "performance performance_fixtures performance_rehearsal",
    "0bc0f8a019d469f7f4f57438aec359fc92c6d011": "projection_math",
    "946777e64bffbcab10dd81658d93cb9edc35e89e": "interaction interaction_fixtures interaction_sim interaction_taxonomy",
    "32352ba6ff7e2db9804cd10a57cc533ffc670bc0": "film_budget film_craft film_evidence film_fixtures film_formats film_timing",
    "daf6c40676d7b511de520a923cd98f4d09f8a5e4": "av_incidents av_operations av_operations_fixtures av_recovery signals",
    "4c8614e23523d8dfca7a5ba39319074c76029c99": (
        "article_fixtures article_gate article_io article_review article_types "
        "commissioning culture_graph culture_io culture_types decision_journal desk_fixtures desk_io desk_monitor "
        "fact_check fact_claims fact_extract fact_fixtures fact_io"
    ),
}
JOURNAL = "_journal_store decision_journal lineage rights"
TRUST_TESTS = ("test_retrieval_journal_integration", "test_trust_boundaries",
               "test_model_benchmark", "test_core", "test_runtime")
OFFLINE_GIT = ["-c", "protocol.allow=never", "-c", "protocol.https.allow=never", "-c", "protocol.ssh.allow=never"]


def _git_files(repo: Path, sha: str, prefix: str) -> dict[str, str]:
    if _git(repo, [*OFFLINE_GIT, "rev-parse", sha + "^{commit}"], 64).decode().strip() != sha:
        raise ValueError("unknown_pinned_release_revision")
    result = {}
    raw = _git(repo, [*OFFLINE_GIT, "ls-tree", "-r", "-z", sha, prefix], 1_000_000)
    for record in raw.split(b"\0"):
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        mode, kind, oid = metadata.decode("ascii").split()
        path = PurePosixPath(raw_path.decode())
        if path.parent.as_posix() != prefix or path.suffix != ".py":
            continue
        if mode not in {"100644", "100755"} or kind != "blob" or not re.fullmatch(r"[a-z][a-z0-9_]*|__[a-z_]+__|_[a-z][a-z0-9_]*", path.stem):
            raise ValueError("unsafe_probe_source")
        result[path.stem] = oid
    return result


def _copy(repo: Path, destination: Path, sha: str, prefix: str, modules: tuple[str, ...] | None = None) -> None:
    files = _git_files(repo, sha, prefix)
    for module in modules or tuple(sorted(files)):
        raw = _git(repo, [*OFFLINE_GIT, "cat-file", "blob", files[module]], 512_000)
        (destination / f"{module}.py").write_bytes(raw)


def main(argv: list[str] | None = None) -> int:
    top = argparse.ArgumentParser(description=__doc__)
    top.add_argument("profile", choices=["specialists", "gateway"])
    top.add_argument("--repo", type=Path, default=Path.cwd(), help="local clone containing pinned Git objects")
    args = top.parse_args(argv)
    try:
        # No git merge, checkout, plugin installation, website content or credentials enter this tree.
        with tempfile.TemporaryDirectory(prefix="vjsmag-release-probe-") as work:
            scratch = Path(work)
            package = scratch / "vjsmag"
            package.mkdir()
            _copy(args.repo, package, MAIN if args.profile == "specialists" else GATEWAY, "src/vjsmag")
            if args.profile == "specialists":
                for sha, modules in SPECIALISTS.items():
                    _copy(args.repo, package, sha, "src/vjsmag", tuple(modules.split()))
            else:
                _copy(args.repo, package, MAIN, "src/vjsmag", tuple(JOURNAL.split()))
                _copy(args.repo, scratch, GATEWAY, "tests", TRUST_TESTS)
            tool_source = Path(__file__).resolve().parents[1] / "src/vjsmag"
            for name in ("release_probe.py", "release_guard.py", "release_demo.py"):
                (package / name).write_bytes((tool_source / name).read_bytes())
            program = "import sys; sys.path.insert(0, sys.argv[1]); from vjsmag.release_probe import main; main(sys.argv[2])"
            return subprocess.run([sys.executable, "-I", "-B", "-c", program, str(scratch), args.profile],
                                  cwd=scratch, env={"PATH": os.defpath, "HOME": str(scratch), "TZ": "UTC"},
                                  timeout=90, check=False).returncode
    except (OSError, ValueError, UnicodeError, KeyError, subprocess.SubprocessError):
        print('{"error":"pinned_candidate_probe_unavailable"}', file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
