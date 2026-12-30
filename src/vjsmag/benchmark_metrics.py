"""Allowlisted benchmark events, local budget accounting and expiring storage."""

from dataclasses import asdict, dataclass, fields
from enum import StrEnum
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
from statistics import median
from threading import Lock
from time import time
from uuid import uuid4


class Task(StrEnum):
    EDITORIAL = "editorial_reasoning"
    AV = "av_troubleshooting"
    VERSION = "software_version"
    CODING = "creative_coding"
    VISION = "image_understanding"
    TRANSLATION = "translation"
    WRITING = "source_grounded_writing"
    EMBEDDING = "embedding_retrieval"
    RERANKING = "reranking"
    SPEECH = "speech_recognition"


class Family(StrEnum):
    RETRIEVAL = "retrieval_only"
    QWEN_VISION = "qwen3.5_9b"
    DEEPSEEK_DISTILL = "deepseek_r1_distill_qwen_14b"
    QWEN_CODER = "qwen3_coder_30b_a3b"
    SMALL_FALLBACK = "qwen3_1.7b"
    QWEN_EMBEDDING = "qwen3_embedding_0.6b"
    QWEN_RERANKER = "qwen3_reranker_0.6b"
    WHISPER = "whisper_large_v3_turbo"


class Backend(StrEnum):
    SQLITE = "sqlite_fts5"
    TRANSFORMERS = "transformers"


class Device(StrEnum):
    CPU = "cpu"
    CUDA = "cuda"


class License(StrEnum):
    APACHE = "Apache-2.0"
    MIT = "MIT"
    BSD = "BSD-3-Clause"
    CUSTOM_REVIEWED = "custom_reviewed"


class Quantization(StrEnum):
    FP32 = "f32"
    FP16 = "f16"
    BF16 = "bf16"


class Phase(StrEnum):
    COLD = "cold"
    WARM = "warm"
    UNMEASURED = "unmeasured"


class Outcome(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    DENIED = "denied"
    ERROR = "error"
    UNMEASURED = "unmeasured"


class Code(StrEnum):
    ACCEPTED = "accepted"
    RUBRIC = "rubric_mismatch"
    CITATION = "citation_mismatch"
    BUDGET = "budget_denied"
    CONTEXT = "context_limit"
    MEMORY = "memory_limit"
    TOKENS = "token_limit"
    TIMEOUT = "timeout"
    PROTOCOL = "invalid_worker_protocol"
    RUNTIME = "runtime_failed"
    CANCELLED = "cancelled"
    ARTIFACT = "artifact_unavailable"
    ISOLATION = "isolation_unavailable"
    UNSUPPORTED = "unsupported_modality"
    EVIDENCE = "evidence_scope_denied"


def run_id() -> str:
    return uuid4().hex


def sha_valid(value: object) -> bool:
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


@dataclass(frozen=True)
class Event:
    run_id: str
    task: Task
    family: Family
    backend: Backend
    device: Device
    phase: Phase
    outcome: Outcome
    code: Code
    executed: bool
    artifact_sha256: str | None = None
    runtime_sha256: str | None = None
    license: License | None = None
    quantization: Quantization | None = None
    context_limit: int | None = None
    workers: int = 1
    attempt: int = 1
    queue_us: int | None = None
    startup_us: int | None = None
    wall_us: int | None = None
    first_token_us: int | None = None
    decode_us: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    peak_rss_bytes: int | None = None
    peak_vram_bytes: int | None = None
    sampled_swap_bytes: int | None = None
    cache_hit: bool | None = None
    citations: int | None = None
    correct_citations: int | None = None
    hit_at_5: bool | None = None
    critical_citation_error: bool | None = None
    speech_reference_words: int | None = None
    speech_word_errors: int | None = None
    local_microunits_per_second: int | None = None
    estimated_local_microunits: int | None = None

    def __post_init__(self) -> None:
        enums = {
            "task": Task, "family": Family, "backend": Backend, "device": Device,
            "phase": Phase, "outcome": Outcome, "code": Code, "license": License, "quantization": Quantization,
        }
        optional = {"license", "quantization"}
        if type(self.run_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", self.run_id):
            raise ValueError("invalid_metric_id")
        flags = {"cache_hit", "hit_at_5", "critical_citation_error"}
        if type(self.executed) is not bool or any(
            getattr(self, flag) is not None and type(getattr(self, flag)) is not bool for flag in flags
        ):
            raise ValueError("invalid_metric_flag")
        if type(self.workers) is not int or self.workers not in (1, 2):
            raise ValueError("invalid_worker_count")
        if type(self.attempt) is not int or not 1 <= self.attempt <= 2:
            raise ValueError("invalid_attempt")
        for name, kind in enums.items():
            value = getattr(self, name)
            if type(value) is not kind and not (value is None and name in optional):
                raise ValueError("invalid_metric_enum")
        hashes = {"artifact_sha256", "runtime_sha256"}
        for name in hashes:
            value = getattr(self, name)
            if value is not None and not sha_valid(value):
                raise ValueError("invalid_metric_digest")
        for field in fields(self):
            if field.name in enums.keys() | hashes | flags | {"run_id", "executed"}:
                continue
            value = getattr(self, field.name)
            if value is not None and (type(value) is not int or not 0 <= value < 2**63):
                raise ValueError("invalid_metric_number")
        if self.outcome is Outcome.ACCEPTED and not self.executed:
            raise ValueError("accepted_task_not_executed")


def serialize(event: Event) -> str:
    if type(event) is not Event:
        raise TypeError("benchmark_event_required")
    event.__post_init__()
    return json.dumps(asdict(event), sort_keys=True, separators=(",", ":"), allow_nan=False)


class Budget:
    """Reserve a bounded cost envelope before dispatch, including retries."""

    def __init__(self, total_microunits: int | None, rate_microunits_per_second: int | None):
        for value in (total_microunits, rate_microunits_per_second):
            if value is not None and (type(value) is not int or not 0 <= value <= 10**12):
                raise ValueError("invalid_local_budget")
        self.total = total_microunits
        self.rate = rate_microunits_per_second
        self._reserved: dict[tuple[str, int], int] = {}
        self._completed: set[tuple[str, int]] = set()
        self._spent = 0
        self._lock = Lock()

    def reserve(self, key: tuple[str, int], wall_us: int) -> bool:
        if type(wall_us) is not int or not 0 < wall_us <= 3_600_000_000:
            raise ValueError("invalid_wall_budget")
        with self._lock:
            if key in self._reserved or key in self._completed:
                return False
            if self.total is not None and self.rate is None:
                return False
            estimate = self._cost(wall_us)
            amount = estimate if estimate is not None else 0
            if self.total is not None and self._spent + sum(self._reserved.values()) + amount > self.total:
                return False
            self._reserved[key] = amount
            return True

    def _cost(self, wall_us: int) -> int | None:
        return None if self.rate is None else (self.rate * wall_us + 999_999) // 1_000_000

    def settle(self, key: tuple[str, int], wall_us: int) -> int | None:
        if type(wall_us) is not int or wall_us < 0:
            raise ValueError("invalid_wall_time")
        with self._lock:
            if key not in self._reserved:
                raise ValueError("unknown_reservation")
            del self._reserved[key]
            self._completed.add(key)
            amount = self._cost(wall_us)
            self._spent += amount if amount is not None else 0
            return amount


def _percentiles(values: list[float]) -> dict[str, float | None]:
    ordered = sorted(values)
    return {
        "p50": median(ordered) if ordered else None,
        "p95": ordered[math.ceil(.95 * len(ordered)) - 1] if ordered else None,
    }


def summarize(events: tuple[Event, ...]) -> dict:
    by_run: dict[str, Event] = {}
    seen = set()
    for event in events:
        key = (event.run_id, event.attempt)
        if key in seen:
            raise ValueError("duplicate_event")
        seen.add(key)
        prior = by_run.get(event.run_id)
        if prior is not None and prior.task is not event.task:
            raise ValueError("mismatched_attempt")
        if prior is None or prior.attempt < event.attempt:
            by_run[event.run_id] = event
    executed = {item.run_id for item in events if item.executed}
    accepted = sum(event.outcome is Outcome.ACCEPTED for event in by_run.values())
    costs = [event.estimated_local_microunits for event in events if event.wall_us is not None]
    cost = sum(value for value in costs if value is not None) if costs and None not in costs else None
    final = tuple(by_run.values())
    citations = sum(event.citations or 0 for event in final)
    relevant_cases = [event for event in final if event.hit_at_5 is not None]
    speech_reference = sum(event.speech_reference_words or 0 for event in final)
    return {
        "runs": len(by_run), "executed": len(executed), "accepted": accepted,
        "rejected_or_failed": sum(event.outcome in {Outcome.REJECTED, Outcome.ERROR}
                                  for event in by_run.values()),
        "attempts": len(events),
        "accepted_task_accuracy": accepted / len(executed) if executed else None,
        "citation_precision": sum(event.correct_citations or 0 for event in final) / citations if citations else None,
        "retrieval_hit_at_5": sum(event.hit_at_5 is True for event in relevant_cases) / len(relevant_cases)
        if relevant_cases else None,
        "critical_citation_errors": sum(event.critical_citation_error is True for event in events),
        "speech_word_error_rate": sum(event.speech_word_errors or 0 for event in final) / speech_reference
        if speech_reference else None,
        "local_cost_estimate_microunits": cost,
        "local_cost_per_accepted_microunits": cost / accepted if cost is not None and accepted else None,
        "provider_billing_microunits": 0,
        "wall_ms": _percentiles([event.wall_us / 1000 for event in events if event.wall_us is not None]),
        "queue_ms": _percentiles([event.queue_us / 1000 for event in events if event.queue_us is not None]),
        "cold_start_ms": _percentiles([event.startup_us / 1000 for event in events
                                        if event.phase is Phase.COLD and event.startup_us is not None]),
        "warm_ready_ms": _percentiles([event.startup_us / 1000 for event in events
                                         if event.phase is Phase.WARM and event.startup_us is not None]),
        "first_token_ms": _percentiles([event.first_token_us / 1000 for event in events
                                         if event.first_token_us is not None]),
        "decode_tokens_per_second": _percentiles([
            (event.output_tokens - 1) * 1_000_000 / event.decode_us for event in events
            if event.output_tokens is not None and event.output_tokens > 1 and event.decode_us
        ]),
        "peak_rss_bytes": max((event.peak_rss_bytes for event in events
                               if event.peak_rss_bytes is not None), default=None),
        "peak_vram_bytes": max((event.peak_vram_bytes for event in events
                                if event.peak_vram_bytes is not None), default=None),
        "sampled_swap_bytes": max((event.sampled_swap_bytes for event in events
                                   if event.sampled_swap_bytes is not None), default=None),
    }


class Journal:
    """Opt-in, owner-only event storage. Retention is applied on access."""

    def __init__(self, directory: Path, retention_hours: int):
        if type(retention_hours) is not int or not 1 <= retention_hours <= 168:
            raise ValueError("invalid_retention")
        resolved = directory.resolve()
        for parent in (resolved, *resolved.parents):
            marker = parent / ".git"
            if marker.is_file() or marker.is_symlink() or (marker / "HEAD").exists():
                raise ValueError("journal_requires_private_directory")
        directory.mkdir(mode=0o700, exist_ok=True)
        mode = directory.lstat()
        if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.geteuid() or mode.st_mode & 0o077:
            raise ValueError("journal_requires_private_directory")
        path = resolved / "benchmark.sqlite3"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            file = os.fstat(fd)
            if not stat.S_ISREG(file.st_mode) or file.st_uid != os.geteuid() or file.st_mode & 0o077 or file.st_nlink != 1:
                raise ValueError("journal_requires_private_file")
        finally:
            os.close(fd)
        self.retention_seconds = retention_hours * 3600
        self.db = sqlite3.connect(path)
        with self.db:
            self.db.execute("PRAGMA secure_delete=ON")
            self.db.execute("""CREATE TABLE IF NOT EXISTS events (
                id TEXT NOT NULL, attempt INTEGER NOT NULL, recorded_at INTEGER NOT NULL,
                body TEXT NOT NULL, PRIMARY KEY (id, attempt)
            )""")
            self._prune()

    def _prune(self) -> None:
        self.db.execute("DELETE FROM events WHERE recorded_at <= ?", (int(time()) - self.retention_seconds,))

    def append(self, event: Event) -> bool:
        body = serialize(event)
        with self.db:
            self._prune()
            old = self.db.execute("SELECT body FROM events WHERE id=? AND attempt=?",
                                  (event.run_id, event.attempt)).fetchone()
            if old:
                if old[0] != body:
                    raise ValueError("conflicting_event")
                return False
            self.db.execute("INSERT INTO events VALUES (?, ?, ?, ?)",
                            (event.run_id, event.attempt, int(time()), body))
            return True

    def count(self) -> int:
        with self.db:
            self._prune()
            return self.db.execute("SELECT count(*) FROM events").fetchone()[0]

    def close(self) -> None:
        self.db.close()
