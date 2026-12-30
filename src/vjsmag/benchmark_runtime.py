"""Approved local artifacts and a bounded, isolated Transformers wire client."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
from threading import Event as CancelEvent
from time import monotonic_ns
from urllib.parse import urlsplit

from .benchmark_cases import Reply
from .benchmark_metrics import Backend, Code, Device, Family, License, Quantization, Task, sha_valid
from .benchmark_runner import Failure, Limits, Observation, Profile, Work

MAX_FRAME = 1_048_576
TEXT_TASKS = frozenset({Task.EDITORIAL, Task.AV, Task.VERSION, Task.CODING, Task.TRANSLATION, Task.WRITING})
MODALITIES = {
    Family.QWEN_VISION: TEXT_TASKS | {Task.VISION},
    Family.DEEPSEEK_DISTILL: TEXT_TASKS,
    Family.QWEN_CODER: frozenset({Task.CODING}),
    Family.SMALL_FALLBACK: TEXT_TASKS,
    Family.QWEN_EMBEDDING: frozenset({Task.EMBEDDING}),
    Family.QWEN_RERANKER: frozenset({Task.RERANKING}),
    Family.WHISPER: frozenset({Task.SPEECH}),
}


def _outside_git(path: Path) -> Path:
    resolved = path.resolve(strict=True)
    for ancestor in (resolved, *resolved.parents):
        marker = ancestor / ".git"
        if marker.is_file() or marker.is_symlink() or (marker / "HEAD").exists():
            raise ValueError("private_model_path_required")
    return resolved


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return sha256_file(stream)


def sha256_file(stream) -> str:
    value = sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        value.update(block)
    return value.hexdigest()


def artifact_digest(directory: Path) -> str:
    """Hash sorted relative names and every file digest, with no network access."""
    root = _outside_git(directory)
    if directory.is_symlink() or not root.is_dir():
        raise ValueError("invalid_model_directory")
    records = []
    weights = 0
    for member in sorted(root.rglob("*")):
        if member.is_symlink():
            raise ValueError("model_symlink_denied")
        mode = member.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode) or member.suffix.lower() not in {
            ".safetensors", ".json", ".txt", ".md", ".model", ".tiktoken", ".jinja", "",
        } or (not member.suffix and member.name not in {"LICENSE", "NOTICE", "README"}):
            raise ValueError("unsupported_model_artifact")
        weights += member.suffix == ".safetensors"
        records.append((member.relative_to(root).as_posix(), _digest(member)))
        if len(records) > 1024:
            raise ValueError("model_manifest_limit")
    if not weights:
        raise ValueError("local_safetensors_required")
    return sha256(json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Artifact:
    family: Family
    directory: Path
    upstream_revision: str
    card_url: str
    expected_sha256: str
    license: License
    license_file: str
    license_sha256: str
    quantization: Quantization
    context_limit: int
    device: Device

    @classmethod
    def load(cls, manifest: Path) -> Artifact:
        path = _outside_git(manifest)
        info = path.lstat()
        if (
            manifest.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or info.st_size > 16_384
        ):
            raise ValueError("owner_only_model_manifest_required")
        data = json.loads(path.read_text(encoding="utf-8"))
        expected = {
            "family", "directory", "upstream_revision", "card_url", "artifact_sha256", "license",
            "license_file", "license_sha256", "quantization", "context_limit", "device", "operator_approved",
        }
        if type(data) is not dict or set(data) != expected or data["operator_approved"] is not True:
            raise ValueError("operator_approval_required")
        directory = Path(data["directory"])
        if not directory.is_absolute():
            raise ValueError("absolute_model_directory_required")
        artifact = cls(
            Family(data["family"]), directory, data["upstream_revision"], data["card_url"],
            data["artifact_sha256"], License(data["license"]), data["license_file"], data["license_sha256"],
            Quantization(data["quantization"]), data["context_limit"], Device(data["device"]),
        )
        artifact.verify()
        return artifact

    def verify(self) -> None:
        card = urlsplit(self.card_url)
        if (
            self.family not in MODALITIES or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", self.upstream_revision)
            or card.scheme != "https" or not card.netloc or card.username or card.password
            or not sha_valid(self.expected_sha256) or not sha_valid(self.license_sha256)
            or type(self.context_limit) is not int or not 1 <= self.context_limit <= 1_048_576
            or Path(self.license_file).name != self.license_file or self.license_file in {"", ".", ".."}
        ):
            raise ValueError("invalid_model_manifest")
        license_path = self.directory / self.license_file
        if not license_path.is_file() or license_path.is_symlink() or license_path.stat().st_size > 1_048_576:
            raise ValueError("verified_license_file_required")
        if _digest(license_path) != self.license_sha256 or artifact_digest(self.directory) != self.expected_sha256:
            raise ValueError("artifact_digest_mismatch")
        config_path = self.directory / "config.json"
        if not config_path.is_file() or config_path.stat().st_size > 1_048_576:
            raise ValueError("invalid_model_config")
        config = json.loads(config_path.read_text(encoding="utf-8"))
        if type(config) is not dict or config.get("quantization_config"):
            raise ValueError("unsupported_model_config")

    def profile(self, context_limit: int) -> Profile:
        if context_limit not in (4096, 8192, 16384) or context_limit > self.context_limit:
            raise ValueError("context_profile_exceeds_manifest")
        fingerprint = sha256(Path(__file__).with_name("benchmark_worker.py").read_bytes())
        fingerprint.update(_digest(Path(sys.executable).resolve()).encode())
        for package in ("torch", "transformers", "safetensors", "pillow"):
            try:
                public_version = version(package)
            except PackageNotFoundError:
                public_version = "unavailable"
            fingerprint.update(f"{package}={public_version}\n".encode())
        return Profile(
            self.family, Backend.TRANSFORMERS, self.device, context_limit, MODALITIES[self.family],
            self.expected_sha256, fingerprint.hexdigest(), self.license, self.quantization,
        )


def _sandbox(artifact: Artifact) -> tuple[str, ...]:
    bubblewrap = shutil.which("bwrap")
    if sys.platform != "linux" or not bubblewrap:
        raise Failure(Code.ISOLATION)
    cli = [
        bubblewrap, "--unshare-all", "--die-with-parent", "--clearenv", "--ro-bind", "/usr", "/usr",
        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--chdir", "/tmp",
        "--setenv", "HOME", "/tmp", "--setenv", "HF_HUB_OFFLINE", "1",
        "--setenv", "TRANSFORMERS_OFFLINE", "1", "--setenv", "HF_DATASETS_OFFLINE", "1",
        "--setenv", "TOKENIZERS_PARALLELISM", "false",
    ]
    for name in ("/lib", "/lib64", "/bin"):
        path = Path(name)
        if path.is_symlink():
            cli.extend(("--symlink", os.readlink(path), name))
        elif path.is_dir():
            cli.extend(("--ro-bind", name, name))
    if Path("/etc/ld.so.cache").exists():
        cli.extend(("--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache"))
    for prefix in {Path(sys.prefix), Path(sys.base_prefix)}:
        if not prefix.is_relative_to("/usr"):
            cli.extend(("--ro-bind", str(prefix), str(prefix)))
    if artifact.device is Device.CUDA:
        if not Path("/dev/nvidia0").exists() or not Path("/dev/nvidiactl").exists():
            raise Failure(Code.RUNTIME)
        for node in ("/dev/nvidia0", "/dev/nvidiactl", "/dev/nvidia-uvm", "/dev/nvidia-uvm-tools"):
            if Path(node).exists():
                cli.extend(("--dev-bind", node, node))
        cli.extend(("--setenv", "CUDA_VISIBLE_DEVICES", "0"))
    cli.extend(("--ro-bind", str(artifact.directory.resolve()), "/weights",
                "--ro-bind", str(Path(__file__).with_name("benchmark_worker.py").resolve()), "/worker.py"))
    try:
        probe = subprocess.run(
            [*cli, "/usr/bin/true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, env={}, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        raise Failure(Code.ISOLATION) from None
    if probe.returncode:
        raise Failure(Code.ISOLATION)
    return tuple(cli)


class WireSession:
    """One supervised worker. Child text stays on private pipes and in memory."""

    def __init__(
        self, command: tuple[str, ...], profile: Profile, limits: Limits, deadline_ns: int,
        cancel: CancelEvent | None = None,
    ) -> None:
        self.profile = profile
        self.limits = limits
        self.buffer = b""
        self.peak_rss = 0
        self.peak_swap = 0
        self.sampled = False
        self.cancel = cancel
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={}, start_new_session=True,
        )
        try:
            self._send({
                "family": profile.family, "device": profile.device, "quantization": profile.quantization,
                "context": profile.context_limit, "memory_mib": limits.memory_mib, "vram_mib": limits.vram_mib,
            }, deadline_ns)
            event = self._read(deadline_ns)
            if set(event) != {"event"} or event["event"] != "ready":
                self._error(event)
        except BaseException:
            self.close()
            raise

    def _time_left(self, deadline: int) -> float:
        if self.cancel is not None and self.cancel.is_set():
            raise Failure(Code.CANCELLED)
        seconds = (deadline - monotonic_ns()) / 1e9
        if seconds <= 0:
            raise Failure(Code.TIMEOUT)
        return seconds

    def _sample(self) -> None:
        pending = [self.process.pid]
        seen: set[int] = set()
        ram = swap = 0
        while pending and len(seen) < 128:
            pid = pending.pop()
            if pid in seen:
                continue
            seen.add(pid)
            base = Path("/proc") / str(pid)
            try:
                with (base / "status").open(encoding="ascii") as stream:
                    for line in stream:
                        if line.startswith("VmRSS:"):
                            ram += int(line.split()[1]) * 1024
                            self.sampled = True
                        elif line.startswith("VmSwap:"):
                            swap += int(line.split()[1]) * 1024
                children = (base / "task" / str(pid) / "children").read_text().split()
                pending.extend(int(child) for child in children if child.isdecimal())
            except (OSError, UnicodeError, ValueError):
                continue
        self.peak_rss = max(self.peak_rss, ram)
        self.peak_swap = max(self.peak_swap, swap)
        if ram > self.limits.memory_mib * 1024**2 or pending:
            raise Failure(Code.MEMORY)

    def _send(self, event: dict, deadline: int) -> None:
        payload = json.dumps(event, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
        if len(payload) > MAX_FRAME or self.process.stdin is None:
            raise Failure(Code.PROTOCOL)
        fd = self.process.stdin.fileno()
        os.set_blocking(fd, False)
        start = 0
        with selectors.DefaultSelector() as selector:
            selector.register(fd, selectors.EVENT_WRITE)
            while start < len(payload):
                self._sample()
                if not selector.select(min(0.05, self._time_left(deadline))):
                    continue
                try:
                    start += os.write(fd, payload[start:start + 65_536])
                except BlockingIOError:
                    continue
                except BrokenPipeError:
                    raise Failure(Code.RUNTIME) from None

    def _read(self, deadline: int) -> dict:
        if self.process.stdout is None:
            raise Failure(Code.PROTOCOL)
        fd = self.process.stdout.fileno()
        with selectors.DefaultSelector() as selector:
            selector.register(fd, selectors.EVENT_READ)
            while b"\n" not in self.buffer:
                self._sample()
                if not selector.select(min(0.05, self._time_left(deadline))):
                    continue
                data = os.read(fd, 65_536)
                if not data:
                    raise Failure(Code.RUNTIME)
                self.buffer += data
                if len(self.buffer) > MAX_FRAME:
                    raise Failure(Code.PROTOCOL)
        raw, self.buffer = self.buffer.split(b"\n", 1)
        try:
            event = json.loads(raw)
        except (ValueError, RecursionError):
            raise Failure(Code.PROTOCOL) from None
        if type(event) is not dict:
            raise Failure(Code.PROTOCOL)
        return event

    def _error(self, event: dict) -> None:
        allowed = {Code.CONTEXT, Code.MEMORY, Code.RUNTIME, Code.UNSUPPORTED}
        if set(event) == {"event", "code"} and event["event"] == "error" and type(event["code"]) is str:
            code = next((item for item in allowed if item.value == event["code"]), Code.PROTOCOL)
            raise Failure(code)
        raise Failure(Code.PROTOCOL)

    def ready(self, deadline_ns: int) -> None:
        self._send({"event": "ping"}, deadline_ns)
        event = self._read(deadline_ns)
        if event != {"event": "pong"}:
            self._error(event)

    def run(self, work: Work, deadline_ns: int) -> Observation:
        case = work.case
        media = base64.b64encode(case.media).decode() if case.media is not None else None
        started = monotonic_ns()
        self._send({
            "event": "run", "task": case.task, "prompt": case.prompt, "media": media,
            "passages": [{"label": item.label, "text": item.passage} for item in work.passages],
            "max_tokens": self.limits.output_tokens,
        }, deadline_ns)
        first = last = count = 0
        while True:
            event = self._read(deadline_ns)
            if event == {"event": "token"}:
                count += 1
                if count > self.limits.output_tokens:
                    raise Failure(Code.TOKENS)
                last = monotonic_ns()
                first = first or last
                continue
            if event.get("event") != "result":
                self._error(event)
            break
        metrics = ("input_tokens", "output_tokens", "peak_rss_bytes", "peak_vram_bytes", "sampled_swap_bytes")
        if set(event) != {"event", "text", "cited", "abstain", *metrics}:
            raise Failure(Code.PROTOCOL)
        text, cited, abstain = event["text"], event["cited"], event["abstain"]
        if (type(text) is not str or len(text) > 32_768 or type(cited) is not list or len(cited) > 50
                or any(type(label) is not str or len(label) > 128 for label in cited) or type(abstain) is not bool):
            raise Failure(Code.PROTOCOL)
        values = {key: event[key] for key in metrics}
        if any(value is not None and (type(value) is not int or not 0 <= value < 2**63)
               for value in values.values()):
            raise Failure(Code.PROTOCOL)
        if (values["output_tokens"] or 0) != count:
            raise Failure(Code.PROTOCOL)
        if values["input_tokens"] is not None and values["input_tokens"] > self.profile.context_limit:
            raise Failure(Code.CONTEXT)
        if self.sampled:
            values["peak_rss_bytes"] = max(values["peak_rss_bytes"] or 0, self.peak_rss)
            values["sampled_swap_bytes"] = max(values["sampled_swap_bytes"] or 0, self.peak_swap)
        return Observation(
            Reply(text, tuple(cited), abstain), first_token_us=(first - started) // 1000 if count else None,
            decode_us=(last - first) // 1000 if count > 1 else None, **values,
        )

    def close(self) -> None:
        if self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.process.wait()
        if self.process.stdin is not None:
            self.process.stdin.close()
        if self.process.stdout is not None:
            self.process.stdout.close()


def local_factory(artifact: Artifact, profile: Profile, limits: Limits, cancel: CancelEvent):
    if artifact.device is Device.CUDA and not limits.vram_mib:
        raise ValueError("cuda_requires_vram_budget")
    command = (*_sandbox(artifact), sys.executable, "-I", "-B", "/worker.py")

    def open_session(deadline_ns: int) -> WireSession:
        return WireSession(command, profile, limits, deadline_ns, cancel)

    return open_session
