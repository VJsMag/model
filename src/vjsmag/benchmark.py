"""Reproduce the local baseline or evaluate an explicitly approved local artifact."""

from __future__ import annotations

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import platform
import sqlite3
import sys
import tempfile
from threading import Event as CancelEvent
from time import monotonic_ns
from typing import Never

from .benchmark_cases import suite_digest, synthetic_suite
from .benchmark_metrics import Backend, Budget, Code, Device, Event, Family, Journal, Task, sha_valid, summarize
from .benchmark_runner import Failure, Limits, Profile, RetrievalBaseline, run_benchmark
from .benchmark_runtime import Artifact, MODALITIES, local_factory


class MetricsParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(2, '{"error":"invalid_benchmark_options"}\n')


def _options(argv: list[str] | None) -> argparse.Namespace:
    parser = MetricsParser(prog="python -m vjsmag.benchmark")
    parser.add_argument("--model-manifest", type=Path, help="owner-only local approval manifest")
    parser.add_argument("--context", type=int, choices=(4096, 8192, 16384), default=4096)
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    parser.add_argument("--wall-seconds", type=int, default=20)
    parser.add_argument("--output-tokens", type=int, default=256)
    parser.add_argument("--memory-mib", type=int, default=4096)
    parser.add_argument("--vram-mib", type=int, default=0)
    parser.add_argument("--retries", type=int, choices=(0, 1), default=0)
    parser.add_argument("--budget-microunits", type=int)
    parser.add_argument("--local-rate-microunits-per-second", type=int)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--retention-hours", type=int)
    parser.add_argument("--speech-wav", type=Path, help="locally generated synthetic fixture only")
    parser.add_argument("--speech-sha256")
    return parser.parse_args(argv)


def _task_report(events: tuple[Event, ...]) -> dict:
    return {task.value: summarize(tuple(event for event in events if event.task is task)) for task in Task}


def _hardware() -> dict:
    def limit(path: str) -> str | None:
        try:
            return Path(path).read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            return None

    memory = limit("/sys/fs/cgroup/memory.max")
    cpu = limit("/sys/fs/cgroup/cpu.max")
    quota = cpu.split() if cpu else []
    return {
        "os": platform.system() if platform.system() in {"Linux", "Darwin"} else "other",
        "architecture": platform.machine() if platform.machine() in {"x86_64", "arm64", "aarch64"} else "other",
        "memory_limit_bytes": int(memory) if memory and memory.isdecimal() else None,
        "cpu_quota": int(quota[0]) / int(quota[1]) if len(quota) == 2 and all(value.isdecimal() for value in quota)
        and int(quota[1]) else None,
    }


def _speech(path: Path, expected: str) -> bytes:
    if not sha_valid(expected):
        raise ValueError("speech_digest_required")
    with path.open("rb") as stream:
        raw = stream.read(720_001)
    if len(raw) > 720_000 or sha256(raw).hexdigest() != expected:
        raise ValueError("speech_fixture_mismatch")
    return raw


def main(argv: list[str] | None = None) -> int:
    options = _options(argv)
    try:
        if bool(options.journal) != (options.retention_hours is not None):
            raise ValueError("retention_selection_required")
        if options.retention_hours is not None and not 1 <= options.retention_hours <= 168:
            raise ValueError("invalid_retention")
        if bool(options.speech_wav) != bool(options.speech_sha256):
            raise ValueError("speech_digest_required")
        limits = Limits(options.wall_seconds, options.output_tokens, options.memory_mib,
                        options.vram_mib, options.workers, options.retries)
        budget = Budget(options.budget_microunits, options.local_rate_microunits_per_second)
        documents, cases = synthetic_suite()
        if options.speech_wav is not None:
            speech = _speech(options.speech_wav, options.speech_sha256)
            cases = cases[:-1] + (replace(cases[-1], media=speech),)
    except (OSError, ValueError):
        print('{"error":"invalid_benchmark_options"}', file=sys.stderr)
        return 2

    runtime_events: tuple[Event, ...] = ()
    models: dict = {
        family.value: {"status": "unmeasured", "reason": "no_approved_local_artifact"}
        for family in MODALITIES
    }
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        baseline_runtime = sha256(sqlite3.sqlite_version.encode())
        for module in ("retrieval_index.py", "retrieval_ranking.py", "benchmark_runner.py"):
            baseline_runtime.update(Path(__file__).with_name(module).read_bytes())
        baseline = Profile(Family.RETRIEVAL, Backend.SQLITE, Device.CPU, options.context, frozenset(Task),
                           runtime_sha256=baseline_runtime.hexdigest())
        events = run_benchmark(
            baseline, cases, documents, lambda deadline: RetrievalBaseline(documents, root, deadline),
            limits, budget,
        )
        if options.model_manifest is not None:
            try:
                artifact = Artifact.load(options.model_manifest)
                profile = artifact.profile(options.context)
            except (OSError, ValueError, TypeError, RecursionError):
                models["requested_artifact"] = {"status": "unmeasured", "reason": "artifact_or_approval_invalid"}
            else:
                model: dict[str, object] = {
                    "status": "unmeasured", "artifact_sha256": profile.artifact_sha256,
                    "runtime_sha256": profile.runtime_sha256, "license": profile.license,
                    "quantization": profile.quantization, "context_limit": profile.context_limit,
                    "device": profile.device, "backend": profile.backend,
                }
                models[artifact.family.value] = model
                try:
                    cancel = CancelEvent()
                    factory = local_factory(artifact, profile, limits, cancel)
                    with_context = RetrievalBaseline(documents, root, monotonic_ns() + 30_000_000_000)
                    try:
                        runtime_events = run_benchmark(
                            profile, cases, documents, factory, limits, budget,
                            prepare=lambda case: documents if case.task in {Task.EMBEDDING, Task.RERANKING}
                            else with_context.retrieve(case),
                            cancel=cancel,
                        )
                    finally:
                        with_context.close()
                    artifact.verify()
                    model.update(
                        status="measured" if any(item.executed for item in runtime_events) else "unmeasured",
                        overall=summarize(runtime_events), tasks=_task_report(runtime_events),
                        outcomes={code.value: sum(event.code is code for event in runtime_events) for code in Code},
                    )
                except Failure as exc:
                    runtime_events = ()
                    model.update(status="unmeasured", reason=exc.code.value)
                except (OSError, ValueError, TypeError, RecursionError):
                    runtime_events = ()
                    model.update(status="unmeasured", reason="local_artifact_or_runtime_unavailable")

    if options.journal is not None:
        try:
            journal = Journal(options.journal, options.retention_hours)
            try:
                for event in (*events, *runtime_events):
                    journal.append(event)
            finally:
                journal.close()
        except (OSError, ValueError, sqlite3.Error):
            print('{"error":"private_journal_unavailable"}', file=sys.stderr)
            return 2

    print(json.dumps({
        "synthetic_only": True, "production_ready": False, "approved_held_out_executed": 0,
        "synthetic_suite_sha256": suite_digest(cases, documents),
        "context_limit": options.context, "workers": limits.workers, "hardware": _hardware(),
        "retrieval_only": {"backend": baseline.backend, "runtime_sha256": baseline.runtime_sha256,
                           "overall": summarize(events), "tasks": _task_report(events)},
        "models": models, "provider_billing_microunits": 0,
        "release_gates": {"status": "no_go", "required_approved_held_out": 200,
                          "minimum_citation_precision": .95, "minimum_retrieval_hit_at_5": .90,
                          "required_critical_failures": 0, "expert_human_ratings": None},
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
