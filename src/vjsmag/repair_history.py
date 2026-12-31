"""Append-only publishing evidence. A proposed repair is distinct from a measured result."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit
import re

from ._journal_store import Store
from .lineage import text
from .publishing_graph import commit_sha, safe_path


class RepairKind(StrEnum):
    OBSERVATION = "observation"
    PROPOSAL = "proposal"
    TEST = "test"
    SUPERSESSION = "supersession"


class Outcome(StrEnum):
    UNKNOWN = "unknown"
    PASSED = "passed"
    FAILED = "failed"


@dataclass(frozen=True)
class Repair:
    id: str
    sha: str
    kind: RepairKind
    environment: str
    signature: str
    paths: tuple[str, ...]
    summary: str
    evidence: tuple[str, ...] = ()
    parent: str | None = None
    outcome: Outcome = Outcome.UNKNOWN
    command: str | None = None
    resulting_sha: str | None = None
    reviewed_pr: str | None = None
    rollback: str | None = None

    def __post_init__(self) -> None:
        commit_sha(self.sha)
        if self.resulting_sha is not None:
            commit_sha(self.resulting_sha)
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,95}", self.id):
            raise ValueError("invalid_repair_id")
        if type(self.kind) is not RepairKind or type(self.outcome) is not Outcome:
            raise ValueError("invalid_repair_state")
        for value in (self.environment, self.signature, self.summary):
            _summary(value)
        for optional in (self.command, self.rollback):
            if optional is not None:
                _summary(optional)
        if type(self.paths) is not tuple or not 1 <= len(self.paths) <= 64 or len(set(self.paths)) != len(self.paths):
            raise ValueError("invalid_repair_paths")
        for path in self.paths:
            safe_path(path)
        if type(self.evidence) is not tuple or len(self.evidence) > 16:
            raise ValueError("invalid_repair_evidence")
        for reference in (*self.evidence, *((self.reviewed_pr,) if self.reviewed_pr else ())):
            _summary(reference)
            uri = urlsplit(reference)
            if (uri.scheme != "https" or uri.hostname != "github.com" or uri.netloc != "github.com"
                    or uri.query or not re.fullmatch(
                        r"/VJsMag/(?:website|model)/(?:commit/[a-f0-9]{40}|pull/[1-9]\d*"
                        r"|actions/runs/[1-9]\d*(?:/job/[1-9]\d*)?|blob/[a-f0-9]{40}/[^?#]+)", uri.path
                    )):
                raise ValueError("repair_evidence_requires_public_permalink")
            if "/blob/" in uri.path:
                safe_path(uri.path.split("/blob/", 1)[1].split("/", 1)[1])
        if (self.kind is RepairKind.OBSERVATION) != (self.parent is None):
            raise ValueError("repair_parent_required")
        if self.kind is RepairKind.TEST:
            if not self.command or self.outcome is not Outcome.UNKNOWN and (not self.resulting_sha or not self.evidence):
                raise ValueError("measured_repair_needs_command_sha_and_evidence")
        elif self.outcome is not Outcome.UNKNOWN or self.resulting_sha is not None:
            raise ValueError("only_test_can_record_result")


def _summary(value: str) -> None:
    text(value, limit=512)
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("repair_scalar_summary_required")


def decode(row: dict) -> Repair:
    if type(row) is not dict or type(row.get("paths")) is not list or type(row.get("evidence", [])) is not list:
        raise ValueError("invalid_repair_record")
    return Repair(**{**row, "kind": RepairKind(row["kind"]), "outcome": Outcome(row.get("outcome", "unknown")),
                     "paths": tuple(row["paths"]), "evidence": tuple(row.get("evidence", ()))})


@dataclass(frozen=True)
class Match:
    repair: Repair
    score: int
    differences: tuple[str, ...]
    state: str


@dataclass(frozen=True)
class Receipt:
    repair: Repair
    recorded_at: str


class RepairHistory:
    def __init__(self, path: Path, *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._store = Store(path)
        self._clock = clock

    def __enter__(self) -> "RepairHistory":
        return self

    def __exit__(self, *_: object) -> None:
        self._store.db.close()

    def add(self, repair: Repair) -> None:
        allowed = {
            RepairKind.PROPOSAL: {RepairKind.OBSERVATION}, RepairKind.TEST: {RepairKind.PROPOSAL},
            RepairKind.SUPERSESSION: {RepairKind.PROPOSAL, RepairKind.TEST},
        }
        with self._store.transaction(self._clock()) as now:
            if repair.parent is not None:
                previous = self._store.get("publishing_repair", repair.parent)
                if previous is None or RepairKind(previous.data["kind"]) not in allowed[repair.kind]:
                    raise ValueError("incompatible_repair_parent")
                if repair.kind is not RepairKind.SUPERSESSION and previous.data["sha"] != repair.sha:
                    raise ValueError("repair_baseline_sha_mismatch")
            self._store.append("publishing_repair", repair.id, repair.sha, "local-auditor", now, asdict(repair))

    def records(self) -> tuple[Receipt, ...]:
        with self._store.transaction(self._clock()):
            return tuple(Receipt(decode(item.data), item.at) for item in self._store.entries("publishing_repair"))

    def similar(self, *, sha: str, environment: str, signature: str, paths: tuple[str, ...]) -> tuple[Match, ...]:
        commit_sha(sha)
        _summary(environment)
        _summary(signature)
        if not 1 <= len(paths) <= 64:
            raise ValueError("invalid_repair_query")
        for path in paths:
            safe_path(path)
        rows = tuple(item.repair for item in self.records())
        by_id = {row.id: row for row in rows}
        retired = {row.parent for row in rows if row.kind is RepairKind.SUPERSESSION}
        tokens = set(re.findall(r"\w+", signature.casefold()))
        results = []
        for row in rows:
            if row.kind is RepairKind.SUPERSESSION:
                continue
            overlap = len(set(row.paths) & set(paths))
            words = len(tokens & set(re.findall(r"\w+", row.signature.casefold())))
            if not (words or overlap):
                continue
            selected = row.resulting_sha if row.kind is RepairKind.TEST and row.resulting_sha else row.sha
            same_revision, same_env = selected == sha, row.environment == environment
            differences = tuple(label for ok, label in ((same_revision, "different_revision"), (same_env, "different_environment"),
                                                        (set(row.paths) == set(paths), "different_paths")) if not ok)
            if row.id in retired or row.parent in retired or (
                row.parent in by_id and by_id[row.parent].parent in retired
            ):
                state = "superseded"
            elif row.kind is RepairKind.TEST and row.outcome is Outcome.PASSED:
                state = "tested_at_selected_revision" if same_revision and same_env else "historical_test"
            elif row.kind is RepairKind.TEST and row.outcome is Outcome.FAILED:
                state = "test_failed"
            else:
                state = "unverified"
            results.append(Match(row, 4 * overlap + words + 3 * same_revision + 2 * same_env, differences, state))
        return tuple(sorted(results, key=lambda match: (match.state == "superseded", -match.score, match.repair.id)))
