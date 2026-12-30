from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
from threading import Event as CancelEvent, Timer
from time import monotonic_ns
import unittest

from vjsmag.benchmark_cases import Case, Document
from vjsmag.benchmark_metrics import Backend, Budget, Code, Device, Family, Task
from vjsmag.benchmark_runner import Limits, Profile, Work, run_benchmark
from vjsmag.benchmark_runtime import Artifact, WireSession, artifact_digest


class RuntimeContracts(unittest.TestCase):
    def test_local_artifact_requires_exact_license_and_weight_digest(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "fixture"
            directory.mkdir()
            config = directory / "config.json"
            config.write_text("{}")
            weights = directory / "model.safetensors"
            weights.write_bytes(b"synthetic placeholder, never loaded")
            license_path = directory / "LICENSE"
            license_path.write_text("Synthetic license proof")
            manifest = Path(root) / "manifest.json"
            data = {
                "family": "qwen3_1.7b", "directory": str(directory), "upstream_revision": "a" * 40,
                "card_url": "https://example.invalid/synthetic-card", "artifact_sha256": artifact_digest(directory),
                "license": "MIT", "license_file": "LICENSE", "license_sha256": sha256(license_path.read_bytes()).hexdigest(),
                "quantization": "f32", "context_limit": 4096, "device": "cpu", "operator_approved": True,
            }
            manifest.write_text(json.dumps(data))
            manifest.chmod(0o600)
            artifact = Artifact.load(manifest)
            self.assertEqual(artifact.profile(4096).artifact_sha256, data["artifact_sha256"])
            with self.assertRaisesRegex(ValueError, "context_profile"):
                artifact.profile(8192)
            weights.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "artifact_digest_mismatch"):
                artifact.verify()
            (directory / "pytorch_model.bin").write_bytes(b"synthetic disallowed pickle container")
            with self.assertRaisesRegex(ValueError, "unsupported_model_artifact"):
                artifact_digest(directory)

    def test_mock_wire_records_first_token_and_decode_timings(self):
        code = """
import json, sys, time
sys.stdin.readline()
print('{"event":"ready"}', flush=True)
for record in sys.stdin:
    value = json.loads(record)
    if value["event"] == "ping":
        print('{"event":"pong"}', flush=True)
        continue
    for _ in range(3):
        time.sleep(0.005)
        print('{"event":"token"}', flush=True)
    print(json.dumps({
        "event":"result", "text":"AV-70", "cited":["E01"], "abstain":False,
        "input_tokens":10, "output_tokens":3, "peak_rss_bytes":20,
        "peak_vram_bytes":None, "sampled_swap_bytes":0
    }), flush=True)
"""
        profile = Profile(Family.SMALL_FALLBACK, Backend.TRANSFORMERS, Device.CPU, 4096, frozenset({Task.AV}))
        session = WireSession((sys.executable, "-I", "-c", code), profile, Limits(), monotonic_ns() + 2_000_000_000)
        try:
            session.ready(monotonic_ns() + 1_000_000_000)
            result = session.run(Work(
                Case(Task.AV, "Synthetic query", ("AV-70",), ("E01",)),
                (Document("E01", "AV-70 synthetic fixture"),),
            ), monotonic_ns() + 1_000_000_000)
            self.assertEqual((result.input_tokens, result.output_tokens), (10, 3))
            self.assertGreater(result.first_token_us, 0)
            self.assertGreater(result.decode_us, 0)
            self.assertEqual(result.reply.cited, ("E01",))
            self.assertIsNone(result.peak_vram_bytes)
        finally:
            session.close()

    def test_cancellation_closes_a_running_child(self):
        code = """
import sys, time
sys.stdin.readline()
print('{"event":"ready"}', flush=True)
sys.stdin.readline()
time.sleep(20)
"""
        profile = Profile(Family.SMALL_FALLBACK, Backend.TRANSFORMERS, Device.CPU, 4096, frozenset({Task.AV}))
        cancel = CancelEvent()
        sessions = []

        def start(deadline):
            session = WireSession((sys.executable, "-I", "-c", code), profile, Limits(), deadline, cancel)
            sessions.append(session)
            return session

        timer = Timer(.06, cancel.set)

        def prepare(case):
            timer.start()
            return ()

        try:
            (event,) = run_benchmark(
                profile, (Case(Task.AV, "Synthetic query", abstain=True),), (), start, Limits(wall_seconds=3),
                Budget(None, None), prepare=prepare, cancel=cancel,
            )
        finally:
            timer.cancel()
        self.assertTrue(event.executed)
        self.assertEqual(event.code, Code.CANCELLED)
        self.assertIsNotNone(sessions[0].process.poll())
