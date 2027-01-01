"""Reproducible, synthetic-only profiling for a pinned, isolated llama.cpp server."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPException, HTTPResponse
import json
import math
import os
from pathlib import Path
import shutil
import signal
import socket
import statistics
import subprocess
import tempfile
from threading import Event, Thread, Timer
import time
from typing import Any, TypeVar

from .evidence import Claim, Evidence, Review
from .gateway import answer
from .gguf_metadata import inspect
from .policy import Grant
from .retrieval import Context, search
from .workstation_files import file_digest, json_private, unique
from .workstation_runtime import (
    CONTEXTS, KV_BLOCK_BYTES, MIB, Hardware, PreparedRuntime, RuntimePlan, Tuning,
    hardware, plan, plan_prepared, prepare,
)

T = TypeVar("T")
_NOT_RUN = "NOT EXECUTED"
_MAX_RESPONSE = MIB
_OUTPUT_TOKENS = 96
_PRESSURE_FLOOR = 512 * MIB
_CLOCK = time.perf_counter
_FIXTURES = (
    ("cue controller", "The fictional cue controller uses port 47123.", "47123"),
    ("projector rack", "The fictional projector rack has four image outputs.", "four"),
    ("media bridge", "The fictional media bridge uses the display mode called amber.", "amber"),
    ("sync adapter", "The fictional sync adapter should be set to input violet.", "violet"),
)


@dataclass
class Measurements:
    values: dict[str, list[float]] = field(default_factory=dict)

    def call(self, name: str, action: Callable[[], T]) -> T:
        start = _CLOCK()
        result = action()
        self.add(name, (_CLOCK() - start) * 1000)
        return result

    def add(self, name: str, value: float) -> None:
        self.values.setdefault(name, []).append(value)

    def report(self) -> dict[str, dict[str, int | float]]:
        return {name: {"samples": len(samples), "p50": round(statistics.median(samples), 3),
                       "p95": round(sorted(samples)[math.ceil(len(samples) * 0.95) - 1], 3)}
                for name, samples in self.values.items()}


def _prompt(metrics: Measurements, fixture: tuple[str, str, str]) -> tuple[str, str, str]:
    topic, statement, target = fixture
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    evidence = Evidence(f"fixture:{topic.replace(' ', '-')}", "r1", "fixture", statement, "public")
    claim = Claim(f"fixture-claim:{topic}", statement, "fact")
    review = Review(claim.id, evidence.id, "supported", True, "fixture-editor")
    grants = tuple(Grant(evidence.source_ref, "r1", "editor", "profiling", use, now + timedelta(days=1), True)
                   for use in ("index", "retrieve", "infer"))
    context = Context("editor", "profiling", now, grants)
    hits = metrics.call("retrieval_ms", lambda: search(topic, (claim,), {evidence.id: evidence}, (review,), context))
    result = metrics.call("evidence_gate_ms", lambda: answer(hits, context))
    if result.cited_ids != (evidence.id,) or result.candidate != statement:
        raise ValueError("fixture_retrieval_failed")
    prompt = metrics.call("prompt_preparation_ms", lambda: (
        "Use the fictional record below to fill in the missing value. Return exactly one JSON object with "
        'the keys "citation" and "answer". Copy the citation exactly and answer with one word or number.\n'
        + json.dumps({"citation": "E1", "record": result.candidate})
        + f"\nQuestion: What is the specified value for the {topic}?\nJSON:\n"
    ))
    return prompt, "E1", target


def _correct(content: str, citation: str, expected: str) -> bool:
    try:
        row = json.loads(content, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return False
    return (type(row) is dict and set(row) == {"citation", "answer"} and row["citation"] == citation
            and type(row["answer"]) is str and row["answer"].strip().casefold() == expected.casefold())


def _fixture_manifest(folder: Path) -> dict[str, Any]:
    folder.chmod(0o700)
    directory = folder / "model"
    directory.mkdir(mode=0o700)
    model = directory / "fixture.gguf"
    with model.open("xb") as stream:
        stream.write(b"GGUF\x03\x00\x00\x00")
        block = bytes(range(256)) * 4096
        for _ in range(32):
            stream.write(block)
    executable = folder / "fixture-server"
    executable.write_bytes(b"synthetic test marker, never executed")
    executable.chmod(0o700)
    terms = directory / "LICENSE.txt"
    terms.write_text("Synthetic fixture bytes.")
    for path in (model, terms):
        path.chmod(0o600)
    return {"schema": 1, "backend": "llama.cpp", "directory": str(directory), "executable": str(executable),
            "executable_sha256": file_digest(executable), "license_file": "LICENSE.txt", "license": "synthetic",
            "quantization": "not_a_model", "host": "127.0.0.1", "port": 8765, "context": max(CONTEXTS),
            "layers": 32, "kv_heads": 8, "head_dim": 128, "cache_bytes": 2,
            "files": {p.name: file_digest(p) for p in (model, terms)}}


def baseline(repeats: int) -> dict:
    metrics = Measurements()
    passed = 0
    for _ in range(repeats):
        for fixture in _FIXTURES:
            _, citation, target = _prompt(metrics, fixture)
            correct = json.dumps({"citation": citation, "answer": target})
            passed += metrics.call("output_validation_ms", lambda: _correct(correct, citation, target))
    with tempfile.TemporaryDirectory(prefix="vjsmag-profile-") as directory:
        manifest = _fixture_manifest(Path(directory))
        # Fixed memory fixture isolates planner cost from external hardware queries.
        host = Hardware("Linux", "x86_64", 16 * 1024**3, 10 * 1024**3, None, ())
        def rehash() -> list[RuntimePlan]:
            return [metrics.call("rehash_each_context_ms",
                                 lambda: plan("linux-cpu", host, {**manifest, "context": length}))
                    for length in CONTEXTS]

        def reuse() -> list[RuntimePlan]:
            verified = metrics.call("artifact_preflight_once_ms", lambda: prepare("linux-cpu", manifest))
            return [metrics.call("verified_replan_ms",
                                 lambda: plan_prepared(verified, host, context=length))
                    for length in CONTEXTS]

        for trial in range(repeats):
            runs = (("reuse_three_contexts_ms", reuse), ("rehash_three_contexts_ms", rehash))
            if trial % 2:
                runs = runs[::-1]
            first, second = [metrics.call(label, run) for label, run in runs]
            if first != second:
                raise ValueError("reused_plan_mismatch")
    return {"status": "EXECUTED", "kind": "synthetic_python_and_artifact_fixture",
            "artifact_fixture_bytes": 32 * MIB + 8, "retrieval_fixtures_passed": repeats * len(_FIXTURES),
            "validator_fixture_passed": passed, "fixture_total": repeats * len(_FIXTURES), "stages": metrics.report()}


@dataclass
class ProcessMemory:
    pid: int
    device_probe: str | None = None
    device_peak: int | None = None
    peak: int | None = None
    limited: bool = False
    done: Event = field(default_factory=Event)

    def sample(self) -> None:
        if Path("/proc").is_dir():
            with suppress(OSError, ValueError, IndexError):
                for line in Path(f"/proc/{self.pid}/status").read_text().splitlines():
                    if line.startswith("VmHWM:"):
                        value = int(line.split()[1]) * 1024
                        self.peak = max(value, self.peak or 0)
                        return
        else:
            with suppress(OSError, ValueError, subprocess.SubprocessError):
                value = int(subprocess.check_output(
                    ["/bin/ps", "-o", "rss=", "-p", str(self.pid)], stderr=subprocess.DEVNULL, timeout=1
                )) * 1024
                self.peak = max(self.peak or 0, value)

    def _sample_device(self) -> None:
        if self.device_probe is None:
            return
        with suppress(OSError, UnicodeError, subprocess.SubprocessError):
            data = subprocess.check_output(
                [self.device_probe, "--query-compute-apps=pid,used_gpu_memory", "--format=csv,noheader,nounits"],
                stderr=subprocess.DEVNULL, encoding="ascii", timeout=1,
            )
            samples = [int(size.strip()) * MIB for line in data.splitlines()
                       for pid, separator, size in (line.partition(","),)
                       if separator and pid.strip() == str(self.pid) and size.strip().isdecimal()]
            if samples:
                self.device_peak = max(sum(samples), self.device_peak or 0)

    def watch(self) -> None:
        next_device_sample = _CLOCK()
        while not self.done.is_set():
            self.sample()
            host = hardware(accelerators=False)
            if host.memory_pressure or (host.available_bytes is not None and host.available_bytes < _PRESSURE_FLOOR):
                self.limited = True
                with suppress(ProcessLookupError):
                    os.killpg(self.pid, signal.SIGKILL)
                return
            if self.device_probe and _CLOCK() >= next_device_sample:
                self._sample_device()
                next_device_sample = _CLOCK() + 1
            self.done.wait(0.25)


@contextmanager
def _response(port: int, endpoint: str, timeout: float, payload: dict | None = None) -> Iterator[HTTPResponse]:
    # Literal loopback, no proxy, redirects, externally supplied URL, or credentials.
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    connection.connect()
    assert connection.sock is not None
    live = connection.sock

    def interrupt() -> None:
        with suppress(OSError):
            live.shutdown(socket.SHUT_RDWR)

    timer = Timer(timeout, interrupt)
    timer.daemon = True
    timer.start()
    try:
        connection.request("GET" if payload is None else "POST", endpoint,
                           None if payload is None else json.dumps(payload),
                           {"Content-Type": "application/json", "Connection": "close"})
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError("native_http_status")
            yield response
    finally:
        timer.cancel()
        connection.close()


def _tokenize(port: int, text: str, timeout: float, *, special: bool) -> list[int]:
    with _response(port, "/tokenize", timeout, {"content": text, "add_special": special}) as response:
        raw = response.read(_MAX_RESPONSE + 1)
    if len(raw) > _MAX_RESPONSE:
        raise ValueError("native_tokenizer_limit")
    row = json.loads(raw)
    tokens = row.get("tokens") if type(row) is dict else None
    if (type(tokens) is not list or not tokens or len(tokens) > 160_000
            or any(type(token) is not int or not 0 <= token <= 2**31 - 1 for token in tokens)):
        raise ValueError("native_tokenizer_shape")
    return tokens


@dataclass(frozen=True)
class Completion:
    content: str
    first_ms: float
    total_ms: float
    generated_tokens: int
    tokens_per_second: float | None
    prompt_evaluated_tokens: int | None


def _generate(port: int, tokens: list[int], timeout: float, *, reuse: bool) -> Completion:
    payload = {"prompt": tokens, "n_predict": _OUTPUT_TOKENS, "stream": True, "temperature": 0,
               "seed": 42, "cache_prompt": reuse, "id_slot": 0}
    started = _CLOCK()
    first = None
    output = []
    size = events = 0
    with _response(port, "/completion", timeout, payload) as response:
        if response.headers.get_content_type() != "text/event-stream":
            raise ValueError("native_stream_type")
        while line := response.readline(65537):
            size += len(line)
            if len(line) > 65536 or size > _MAX_RESPONSE or events > 512:
                raise ValueError("native_stream_limit")
            if not line.startswith(b"data:"):
                continue
            events += 1
            row = json.loads(line[5:])
            if type(row) is not dict or type(row.get("content")) is not str:
                raise ValueError("native_stream_shape")
            if row["content"]:
                if first is None:
                    first = (_CLOCK() - started) * 1000
                output.append(row["content"])
            if row.get("stop") is True:
                timings = row.get("timings")
                if type(timings) is not dict:
                    raise ValueError("native_timing_shape")
                generated = timings.get("predicted_n")
                elapsed = timings.get("predicted_ms")
                evaluated = timings.get("prompt_n")
                if (first is None or type(generated) is not int or not 1 <= generated <= _OUTPUT_TOKENS
                        or not isinstance(elapsed, (int, float)) or isinstance(elapsed, bool)
                        or not 0 <= elapsed <= timeout * 1000
                        or (evaluated is not None and (type(evaluated) is not int or not 0 <= evaluated <= len(tokens)))):
                    raise ValueError("native_timing_values")
                speed = generated * 1000 / elapsed if elapsed else None
                if speed is not None and not math.isfinite(speed):
                    raise ValueError("native_timing_values")
                return Completion("".join(output), first, (_CLOCK() - started) * 1000, generated, speed, evaluated)
    raise ValueError("native_stream_incomplete")


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _ready(process: subprocess.Popen, port: int, timeout: float, memory: ProcessMemory) -> None:
    until = _CLOCK() + timeout
    while (remaining := until - _CLOCK()) > 0 and process.poll() is None and not memory.limited:
        try:
            with _response(port, "/health", min(remaining, 0.5)) as result:
                if json.loads(result.read(4096)) == {"status": "ok"} and process.poll() is None:
                    return
        except (ValueError, OSError, HTTPException):
            time.sleep(min(max(0, until - _CLOCK()), 0.1))
    raise ValueError("native_startup_failed")


@contextmanager
def _server(prepared: PreparedRuntime, config: RuntimePlan, timeout: float,
            metrics: Measurements) -> Iterator[tuple[int, ProcessMemory]]:
    if not config.ready or prepared.backend != "llama.cpp":
        raise ValueError("runtime_plan_not_ready")
    port = _port()
    argv = list(config.argv)
    argv[argv.index("--port", 4) + 1] = str(port)
    prepared.assert_current()
    started = _CLOCK()
    with tempfile.TemporaryDirectory(prefix="vjsmag-llama-") as workdir:
        with subprocess.Popen(argv, env={**config.environment, "PATH": os.defpath, "HOME": workdir,
                                         "LANG": "C", "TMPDIR": workdir},
                              cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, start_new_session=True) as process:
            device_probe = shutil.which("nvidia-smi") if config.accelerator == "cuda" else None
            memory = ProcessMemory(process.pid, device_probe)
            monitor = Thread(target=memory.watch, daemon=True)
            monitor.start()
            try:
                _ready(process, port, timeout, memory)
                metrics.add("model_startup_to_ready_ms", (_CLOCK() - started) * 1000)
                yield port, memory
                prepared.assert_current()
            except (OSError, HTTPException, ValueError, RecursionError) as exc:
                if memory.limited:
                    raise MemoryError("native_memory_pressure") from exc
                raise
            finally:
                memory.done.set()
                if process.poll() is None:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                monitor.join(timeout=3)


def _record(metrics: Measurements, port: int, tokens: list[int], timeout: float, citation: str,
            expected: str, phase: str, *, reuse: bool) -> bool:
    result = _generate(port, tokens, timeout, reuse=reuse)
    metrics.add(f"{phase}.ttft_ms", result.first_ms)
    metrics.add(f"{phase}.generation_total_ms", result.total_ms)
    metrics.add(f"{phase}.generated_tokens", result.generated_tokens)
    if result.tokens_per_second is not None:
        metrics.add(f"{phase}.decode_tokens_per_second", result.tokens_per_second)
    if result.prompt_evaluated_tokens is not None:
        metrics.add(f"{phase}.prompt_evaluated_tokens", result.prompt_evaluated_tokens)
    return metrics.call(f"{phase}.output_validation_ms", lambda: _correct(result.content, citation, expected))


def _sweep(prepared: PreparedRuntime, config: RuntimePlan, *, repeats: int, timeout: float,
           reuse: bool) -> dict:
    metrics = Measurements()
    exact = warm_exact = 0
    lengths = []
    try:
        with _server(prepared, config, timeout, metrics) as (port, memory):
            # Token IDs make the context fill exact without guessing characters per token.
            padding = metrics.call("tokenization_ms", lambda: _tokenize(port, " Neutral fixture." * 8192, timeout, special=True))
            for _ in range(repeats):
                for fixture in _FIXTURES:
                    prompt, cid, expected = _prompt(metrics, fixture)
                    tail = metrics.call("tokenization_ms", lambda: _tokenize(port, "\n\n" + prompt, timeout, special=False))
                    length = config.context * 9 // 10
                    if not len(tail) < length <= len(padding) + len(tail) or length + _OUTPUT_TOKENS > config.context:
                        raise ValueError("native_context_fit")
                    tokens = padding[:length - len(tail)] + tail
                    lengths.append(len(tokens))
                    phase = "first_request" if len(lengths) == 1 else "no_reuse"
                    exact += _record(metrics, port, tokens, timeout, cid, expected, phase, reuse=False)
                    if reuse:
                        # Prime the exact synthetic prompt with caching enabled. Score the next call.
                        _generate(port, tokens, timeout, reuse=True)
                        warm_exact += _record(metrics, port, tokens, timeout, cid, expected, "reuse", reuse=True)
                    if memory.limited:
                        raise MemoryError("native_memory_pressure")
            memory.sample()
    except MemoryError:
        return {"status": "FAILED", "code": "native_memory_pressure", "fallback": "retrieval_only"}
    except (OSError, HTTPException, ValueError, RecursionError, subprocess.SubprocessError):
        return {"status": "FAILED", "code": "native_runtime_or_protocol", "fallback": "retrieval_only"}
    total = repeats * len(_FIXTURES)
    return {"status": "EXECUTED", "stages": metrics.report(), "prompt_tokens": lengths[0],
            "peak_process_rss_bytes": memory.peak, "peak_device_bytes": memory.device_peak,
            "quality": {"exact": exact, "total": total, "accuracy": exact / total,
                        "reuse_exact": warm_exact if reuse else None, "delta_vs_reference": None}}


def _model(slot: int, path: Path, args: argparse.Namespace) -> dict:
    prepared = prepare(args.profile, json_private(path))
    if prepared.backend != "llama.cpp":
        raise ValueError("gguf_required")
    metadata = inspect(prepared.model)
    arch = metadata["general.architecture"]
    layers, heads, dim, width = prepared.dimensions
    model_limit = metadata.get(f"{arch}.context_length")
    counts = metadata.get(f"{arch}.attention.head_count")
    embedding = metadata.get(f"{arch}.embedding_length")
    inferred = embedding // counts if type(embedding) is int and type(counts) is int and counts > 0 else None
    actual_heads = metadata.get(f"{arch}.attention.head_count_kv", counts)
    key = metadata.get(f"{arch}.attention.key_length", inferred)
    value = metadata.get(f"{arch}.attention.value_length", inferred)
    if (type(model_limit) is not int or model_limit <= 0 or metadata.get(f"{arch}.block_count") != layers
            or actual_heads != heads or key != dim or value != dim or width != 2):
        raise ValueError("unsupported_or_mismatched_gguf_dimensions")
    prepared.assert_current()
    report: dict = {"slot": slot, "artifact_sha256": prepared.artifact_sha256,
                    "runtime_sha256": prepared.runtime_sha256, "gguf_file_type_code": metadata.get("general.file_type"),
                    "contexts": []}
    tuning = Tuning(kv_cache=args.kv_cache or "f16", mmap=not args.no_mmap)
    for context in CONTEXTS:
        if context > min(prepared.context, model_limit):
            report["contexts"].append({"context": context, "status": _NOT_RUN, "code": "above_declared_context"})
            continue
        config = plan_prepared(prepared, hardware(), context=context, tuning=tuning)
        result = (_sweep(prepared, config, repeats=args.repeats, timeout=args.timeout, reuse=args.prefix_reuse)
                  if config.ready else {"status": _NOT_RUN, "code": config.code})
        report["contexts"].append({"context": context, "requested_accelerator": config.accelerator,
                                   "kv_cache": config.kv_cache, "mmap": config.mmap, **result})
    executed = [row for row in report["contexts"] if row["status"] == "EXECUTED"]
    if executed:
        reference = executed[0]["quality"]["accuracy"]
        for row in executed:
            row["quality"]["delta_vs_shortest_context"] = round(row["quality"]["accuracy"] - reference, 6)
    return report


def _compare(models: list[dict], reference: int) -> None:
    selected = models[reference - 1]
    matches = {(row["context"], row["requested_accelerator"], row["kv_cache"], row["mmap"]): row
               for row in selected["contexts"] if row["status"] == "EXECUTED"}
    for model in models:
        for row in model["contexts"]:
            if (row["status"] != "EXECUTED" or model.get("runtime_sha256") != selected.get("runtime_sha256")):
                continue
            key = row["context"], row["requested_accelerator"], row["kv_cache"], row["mmap"]
            if baseline_row := matches.get(key):
                row["quality"]["delta_vs_reference"] = round(
                    row["quality"]["accuracy"] - baseline_row["quality"]["accuracy"], 6
                )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--manifest", type=Path, action="append", default=[])
    parser.add_argument("--profile", choices=("linux-cpu", "linux-nvidia", "apple-silicon"), default="linux-cpu")
    parser.add_argument("--isolated-host", action="store_true", help="Attest OS-level egress isolation of the launcher")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--prefix-reuse", action="store_true")
    parser.add_argument("--no-mmap", action="store_true")
    parser.add_argument("--kv-cache", choices=KV_BLOCK_BYTES)
    parser.add_argument("--reference", type=int, help="1-based manifest slot for matched accuracy deltas")
    args = parser.parse_args(argv)
    if not 1 <= args.repeats <= 10 or not 1 <= args.timeout <= 300 or len(args.manifest) > 4:
        parser.error("benchmark limits exceeded")
    if args.manifest and not args.isolated_host:
        parser.error("native mode requires an independently isolated host")
    if args.reference is not None and not 1 <= args.reference <= len(args.manifest):
        parser.error("reference must identify an input manifest slot")
    host = hardware()
    report = {"schema": 1, "platform": {"system": host.system, "architecture": host.architecture,
                                      "system_memory_bytes": host.system_bytes, "metal_detected": host.metal,
                                      "cuda_device_count": len(host.nvidia)},
              "baseline": baseline(args.repeats), "reference": args.reference, "models": [],
              "native_status": _NOT_RUN, "native_code": "no_approved_artifacts_supplied",
              "native_metrics": {name: _NOT_RUN for name in (
                  "startup", "tokenization", "generation", "ttft", "tokens_per_second", "peak_process_rss",
                  "peak_device_memory", "quality",
              )}}
    models = []
    for index, path in enumerate(args.manifest, 1):
        try:
            models.append(_model(index, path, args))
        except (OSError, ValueError, TypeError, RecursionError):
            models.append({"slot": index, "contexts": [], "status": _NOT_RUN, "code": "artifact_or_metadata_rejected"})
    if models:
        if args.reference is not None:
            _compare(models, args.reference)
        report.update(models=models, native_code="see_model_rows",
                      native_status="SEE MODEL ROWS", native_metrics="SEE MODEL ROWS")
    print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False))
    incomplete = any(len(model["contexts"]) != len(CONTEXTS)
                     or any(row["status"] != "EXECUTED" for row in model["contexts"]) for model in models)
    return 4 if incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
