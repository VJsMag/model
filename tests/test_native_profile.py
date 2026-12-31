from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import struct
from threading import Thread

import pytest

from vjsmag.gguf_metadata import inspect
from vjsmag.native_profile import _compare, _correct, _generate, _tokenize, baseline, main
from vjsmag.workstation_files import file_digest
from vjsmag.workstation_runtime import Hardware, MIB, Tuning, plan_prepared, prepare


def _gguf_string(value: str) -> bytes:
    raw = value.encode()
    return struct.pack("<Q", len(raw)) + raw


def _gguf(fields: list[tuple[str, int, bytes]]) -> bytes:
    return struct.pack("<4sIQQ", b"GGUF", 3, 1, len(fields)) + b"".join(
        _gguf_string(name) + struct.pack("<I", tag) + raw for name, tag, raw in fields
    )


_FIELDS = [
    ("general.architecture", 8, _gguf_string("fixture")),
    ("general.file_type", 4, struct.pack("<I", 15)),
    ("fixture.context_length", 4, struct.pack("<I", 16384)),
    ("tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 2) + _gguf_string("first") + _gguf_string("second")),
]


@pytest.fixture
def local_runtime(tmp_path: Path) -> dict:
    root = tmp_path / "weights"
    root.mkdir(mode=0o700)
    model = root / "synthetic.gguf"
    model.write_bytes(_gguf(_FIELDS))
    terms = root / "LICENSE.txt"
    terms.write_text("Test only.")
    for path in (model, terms):
        path.chmod(0o600)
    executable = tmp_path / "llama-fixture"
    executable.write_text("Test marker, not executable in tests.")
    executable.chmod(0o700)
    tmp_path.chmod(0o700)
    return {"schema": 1, "backend": "llama.cpp", "directory": str(root), "executable": str(executable),
            "executable_sha256": file_digest(executable), "license_file": terms.name, "license": "synthetic",
            "quantization": "test", "host": "127.0.0.1", "port": 8765, "context": 16384,
            "layers": 32, "kv_heads": 8, "head_dim": 128, "cache_bytes": 2,
            "files": {p.name: file_digest(p) for p in (model, terms)}}


def test_prepared_plans_avoid_rehash_and_fail_on_inventory_changes(local_runtime, monkeypatch):
    prepared = prepare("linux-cpu", local_runtime)
    import vjsmag.workstation_runtime as module

    def unexpected(_path):
        raise AssertionError("artifact rehashed")

    monkeypatch.setattr(module, "file_digest", unexpected)
    host = Hardware("Linux", "x86_64", 32 * 1024**3, 12 * 1024**3, None, ())
    assert [plan_prepared(prepared, host, context=ctx).context for ctx in (4096, 8192, 16384)] == [4096, 8192, 16384]
    prepared.model.write_bytes(prepared.model.read_bytes() + b"x")
    with pytest.raises(ValueError, match="verified_artifact_changed"):
        plan_prepared(prepared, host)


def test_separate_device_budget_and_explicit_fallback(local_runtime):
    prepared = prepare("linux-nvidia", local_runtime)
    host = Hardware("Linux", "x86_64", 32 * 1024**3, 12 * 1024**3, None, ((16 * 1024**3, 1500 * MIB),))
    failed = plan_prepared(prepared, host)
    assert failed.code == "low_device_memory" and not failed.argv
    assert failed.available_bytes > failed.device_available_bytes
    cpu = plan_prepared(prepared, host, tuning=Tuning(allow_cpu=True))
    assert cpu.ready and cpu.code == "ready_fallback_estimate" and cpu.context == 16384
    assert cpu.environment["CUDA_VISIBLE_DEVICES"] == "" and cpu.gpu_layers == 0
    assert "--no-kv-offload" in cpu.argv and cpu.argv[cpu.argv.index("--device") + 1] == "none"
    apple = Hardware("Darwin", "arm64", 32 * 1024**3, 12 * 1024**3, True, ())
    assert plan_prepared(prepared, apple, tuning=Tuning(allow_cpu=True)).code == "profile_unavailable"
    cuda = replace(host, nvidia=((16 * 1024**3, 8 * 1024**3),), cuda_selector="GPU-fixture")
    ready = plan_prepared(prepared, cuda)
    assert ready.ready and ready.gpu_layers == 999 and ready.environment["CUDA_VISIBLE_DEVICES"] == "GPU-fixture"


def test_pressure_context_mmap_and_kv_block_cost(local_runtime):
    prepared = prepare("apple-silicon", local_runtime)
    apple = Hardware("Darwin", "arm64", 16 * 1024**3, 4 * 1024**3, True, ())
    exact = plan_prepared(prepared, apple)
    assert not exact.ready and exact.code == "low_memory"
    smaller = plan_prepared(prepared, apple, tuning=Tuning(minimum_context=4096))
    assert smaller.context == 8192 and smaller.requested_context == 16384
    assert smaller.ready and smaller.accelerator == "metal" and smaller.device_available_bytes is None
    quantized = plan_prepared(prepared, apple, tuning=Tuning(kv_cache="q8_0", mmap=False))
    assert quantized.ready and quantized.context == 16384
    assert quantized.kv_bytes == 2 * 16384 * 32 * 8 * 4 * 34
    assert "--no-mmap" in quantized.argv and "--flash-attn" in quantized.argv
    warning = plan_prepared(prepared, replace(apple, memory_pressure=True),
                            tuning=Tuning(minimum_context=4096, allow_cpu=True, kv_cache="q4_0"))
    assert not warning.argv and warning.code == "memory_pressure" and warning.diagnostic()["fallback"] == "retrieval_only"


def test_gguf_metadata_read_bounds_and_duplicates(local_runtime):
    prepared = prepare("linux-cpu", local_runtime)
    assert inspect(prepared.model) == {"general.architecture": "fixture", "general.file_type": 15,
                                       "fixture.context_length": 16384}
    prepared.model.write_bytes(_gguf([*_FIELDS, _FIELDS[0]]))
    with pytest.raises(ValueError, match="gguf_duplicate_metadata"):
        inspect(prepared.model)
    prepared.model.write_bytes(_gguf(_FIELDS)[:-4])
    with pytest.raises(ValueError, match="gguf_metadata_bounds"):
        inspect(prepared.model)


@contextmanager
def _native_transport(*, fail: bool = False) -> Iterator[tuple[int, list[dict]]]:
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(request)
            if self.path == "/tokenize":
                data = b'{"tokens":[3,7,9]}'
                mime = "application/json"
            else:
                first = {"content": '{"citation":"E1",', "stop": False}
                last = {"content": '"answer":"amber"}', "stop": not fail,
                        "timings": {"predicted_n": 5, "predicted_ms": 50, "prompt_n": 3}}
                data = b"".join(b"data: " + json.dumps(row).encode() + b"\n\n" for row in (first, last))
                mime = "text/event-stream"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            worker.join()


def test_native_http_token_and_stream_measurements_and_reuse():
    with _native_transport() as (port, requests):
        tokens = _tokenize(port, "fixture", 2, special=True)
        result = _generate(port, tokens, 2, reuse=True)
    assert requests[0]["add_special"] is True
    assert requests[1]["prompt"] == [3, 7, 9] and requests[1]["cache_prompt"] is True
    assert 0 < result.first_ms <= result.total_ms
    assert result.tokens_per_second == 100
    assert _correct(result.content, "E1", "amber")
    assert not _correct(result.content, "E2", "amber")
    assert not _correct('{"citation":"E1","citation":"E1","answer":"amber"}', "E1", "amber")
    with _native_transport(fail=True) as (port, _):
        with pytest.raises(ValueError, match="native_stream_incomplete"):
            _generate(port, tokens, 2, reuse=False)


def test_baseline_and_native_mode_isolation_required(capsys):
    results = baseline(1)
    assert results["fixture_total"] == results["validator_fixture_passed"] == results["retrieval_fixtures_passed"] == 4
    assert results["stages"]["verified_replan_ms"]["samples"] == 3
    with pytest.raises(SystemExit) as exc:
        main(["--manifest", "/ignored"])
    assert exc.value.code == 2
    assert "independently isolated host" in capsys.readouterr().err


def test_comparison_requires_matching_runtime_and_context():
    def row(length, accuracy):
        return {"context": length, "status": "EXECUTED", "requested_accelerator": "cpu",
                "kv_cache": "f16", "mmap": True, "quality": {"accuracy": accuracy, "delta_vs_reference": None}}

    a, b, c, d = row(4096, 0.75), row(4096, 0.5), row(8192, 0.5), row(4096, 1)
    _compare([{"runtime_sha256": "a", "contexts": [a]}, {"runtime_sha256": "a", "contexts": [b, c]},
              {"runtime_sha256": "b", "contexts": [d]}], 1)
    assert b["quality"]["delta_vs_reference"] == -0.25
    assert c["quality"]["delta_vs_reference"] is d["quality"]["delta_vs_reference"] is None


def test_full_sweep_with_pinned_synthetic_server(local_runtime, tmp_path, monkeypatch, capsys):
    import sys

    from vjsmag import native_profile

    manifest = local_runtime
    root = Path(manifest["directory"])
    model = root / "synthetic.gguf"
    dimensions = {
        "fixture.block_count": 32, "fixture.attention.head_count_kv": 8,
        "fixture.attention.key_length": 128, "fixture.attention.value_length": 128,
    }
    model.write_bytes(_gguf([*_FIELDS, *((key, 4, struct.pack("<I", value)) for key, value in dimensions.items())]))
    manifest["files"][model.name] = file_digest(model)
    executable = Path(manifest["executable"])
    executable.write_text(f"#!{sys.executable}\n" + '''
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    def send(self, data, mime="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        self.send(b'{"status":"ok"}')
    def do_POST(self):
        row = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/tokenize":
            sizes = (16000 if row["add_special"] else 8)
            self.send(json.dumps({"tokens": [5] * sizes}).encode())
        else:
            assert len(row["prompt"]) + row["n_predict"] <= int(sys.argv[sys.argv.index("--ctx-size") + 1])
            response = {"content": '{"citation":"E1","answer":"amber"}', "stop": True,
                        "timings": {"predicted_n": 5, "predicted_ms": 50, "prompt_n": len(row["prompt"])}}
            self.send(b"data: " + json.dumps(response).encode() + b"\\n\\n", "text/event-stream")
HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Handler).serve_forever()
''')
    manifest["executable_sha256"] = file_digest(executable)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    path.chmod(0o600)
    monkeypatch.setattr(native_profile, "hardware",
                        lambda **_: Hardware("Linux", "x86_64", 32 * 1024**3, 10 * 1024**3, None, ()))
    assert main(["--manifest", str(path), "--isolated-host", "--repeats", "1",
                 "--reference", "1", "--prefix-reuse", "--timeout", "4"]) == 0
    output = capsys.readouterr().out
    assert str(tmp_path) not in output and "amber" not in output
    rows = json.loads(output)["models"][0]["contexts"]
    assert [row["prompt_tokens"] for row in rows] == [3686, 7372, 14745]
    assert all(row["status"] == "EXECUTED" and row["quality"]["exact"] == 1
               and row["quality"]["reuse_exact"] == 1 and row["quality"]["delta_vs_reference"] == 0 for row in rows)
