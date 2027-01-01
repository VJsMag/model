"""Workstation hardware preflight and pinned local runtime plans."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
from typing import Any

from .workstation_files import PROFILES, digest_value, file_digest, keys, private_dir, private_file, scalar

MIB = 1024**2
CONTEXTS = (4096, 8192, 16384)
KV_BLOCK_BYTES = {"f16": 64, "q8_0": 34, "q4_0": 18}


def _probe(argv: list[str]) -> str | None:
    try:
        output = subprocess.run(argv, check=True, capture_output=True, timeout=4, encoding="utf-8")
        return output.stdout if len(output.stdout) < 65536 else None
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None


@dataclass(frozen=True)
class Hardware:
    system: str
    architecture: str
    system_bytes: int | None
    available_bytes: int | None
    metal: bool | None
    nvidia: tuple[tuple[int, int], ...]
    memory_pressure: bool = False
    cuda_selector: str | None = None


def hardware(*, accelerators: bool = True) -> Hardware:
    system, arch = platform.system(), platform.machine().lower()
    total = available = None
    metal = None
    pressure = False
    cuda_selector = None
    nvidia: tuple[tuple[int, int], ...] = ()
    if system == "Darwin":
        raw = _probe(["/usr/sbin/sysctl", "-n", "hw.memsize"])
        if raw and raw.strip().isascii() and raw.strip().isdigit():
            total = int(raw.strip())
        vm = _probe(["/usr/bin/vm_stat"])
        if vm:
            import re

            page = re.search(r"page size of (\d+) bytes", vm)
            counts = dict(re.findall(r"^Pages (free|inactive|speculative):\s+(\d+)", vm, re.M))
            if page and "free" in counts:
                available = int(page[1]) * sum(map(int, counts.values()))
        level = _probe(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"])
        pressure = bool(level and level.strip() in {"2", "4"})
        if accelerators and arch == "arm64":
            output = _probe(["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"])
            if output:
                try:
                    metal = any("spdisplays_metal" in adapter for adapter in json.loads(output).get("SPDisplaysDataType", []))
                except (TypeError, ValueError):
                    metal = None
    elif system == "Linux":
        try:
            with Path("/proc/meminfo").open(encoding="ascii") as stream:
                info = {name: int(values.split()[0]) * 1024 for line in stream
                        if (name := line.partition(":")[0]) in {"MemTotal", "MemAvailable"}
                        for values in (line.partition(":")[2],)}
            total, available = info.get("MemTotal"), info.get("MemAvailable")
            # Apply ancestor limits as well as the process's own cgroup limit.
            root = Path("/sys/fs/cgroup")
            for line in Path("/proc/self/cgroup").read_text(encoding="ascii").splitlines():
                if line.startswith("0::"):
                    member = root / line[3:].lstrip("/")
                    # The mount may be rooted at an ancestor in a cgroup namespace.
                    if not member.is_dir() or ".." in member.parts:
                        member = root
                    for group in (member, *member.parents):
                        if not group.is_relative_to(root):
                            break
                        if not (group / "memory.current").is_file():
                            continue
                        used = int((group / "memory.current").read_text(encoding="ascii"))
                        for name in ("memory.max", "memory.high"):
                            ceiling = (group / name).read_text(encoding="ascii").strip()
                            if ceiling.isdecimal():
                                bound = int(ceiling)
                                if name == "memory.max":
                                    total = min(total, bound) if total is not None else bound
                                remaining = max(0, bound - used)
                                available = min(available, remaining) if available is not None else remaining
                                pressure |= name == "memory.high" and remaining == 0
                    break
        except (OSError, UnicodeError, ValueError, IndexError):
            pass
        smi = shutil.which("nvidia-smi") if accelerators else None
        if smi and (output := _probe([smi, "--query-gpu=uuid,memory.total,memory.free", "--format=csv,noheader,nounits"])):
            results = []
            for line in output.splitlines()[:32]:
                fields = [part.strip() for part in line.split(",")]
                if len(fields) != 3:
                    continue
                uuid, whole, free = fields
                if (uuid.startswith("GPU-") and uuid[4:].replace("-", "").isalnum()
                        and whole.isdecimal() and free.isdecimal() and int(free) <= int(whole)):
                    if cuda_selector is None:
                        cuda_selector = uuid
                    results.append((int(whole) * MIB, int(free) * MIB))
            nvidia = tuple(results)
    return Hardware(system, arch, total, available, metal, nvidia, pressure, cuda_selector)



def compatible(profile: str, host: Hardware) -> bool:
    if profile == "apple-silicon":
        return host.system == "Darwin" and host.architecture == "arm64"
    if profile == "linux-nvidia":
        return host.system == "Linux" and bool(host.nvidia)
    return profile == "linux-cpu" and host.system == "Linux"


@dataclass(frozen=True)
class RuntimePlan:
    backend: str
    context: int
    weight_bytes: int
    kv_bytes: int
    required_bytes: int
    available_bytes: int | None
    ready: bool
    code: str
    argv: tuple[str, ...]
    environment: dict[str, str]

    accelerator: str = "cpu"
    gpu_layers: int = 0
    device_required_bytes: int = 0
    device_available_bytes: int | None = None
    requested_context: int = 0
    kv_cache: str = "manifest"
    mmap: bool | None = None

    def diagnostic(self) -> dict:
        return {"backend": self.backend, "context": self.context, "weight_bytes": self.weight_bytes,
                "kv_bytes": self.kv_bytes, "estimated_required_bytes": self.required_bytes,
                "available_budget_bytes": self.available_bytes, "ready": self.ready, "code": self.code,
                "requested_context": self.requested_context, "accelerator": self.accelerator,
                "gpu_layers": self.gpu_layers, "estimated_device_bytes": self.device_required_bytes,
                "available_device_budget_bytes": self.device_available_bytes, "kv_cache": self.kv_cache,
                "mmap": self.mmap, "fallback": ("retrieval_only" if not self.ready else None)}


def _fingerprint(path: Path) -> tuple[int, ...]:
    info = path.lstat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_mode, info.st_uid, info.st_nlink)


@dataclass(frozen=True)
class Tuning:
    minimum_context: int | None = None
    allow_cpu: bool = False
    kv_cache: str | None = None
    mmap: bool = True


@dataclass(frozen=True)
class PreparedRuntime:
    profile: str
    backend: str
    executable: Path
    model: Path
    port: int
    context: int
    dimensions: tuple[int, int, int, int]
    weights: int
    artifact_sha256: str | None
    runtime_sha256: str
    quantization: str
    inventory: tuple[tuple[Path, tuple[int, ...]], ...]

    def assert_current(self) -> None:
        try:
            if all(_fingerprint(path) == expected for path, expected in self.inventory):
                return
        except OSError:
            pass
        raise ValueError("verified_artifact_changed")


def _tracked(root: Path, raw: Any, required: set[str]) -> dict[str, Path]:
    if type(raw) is not dict or not raw or len(raw) > 1024 or not required <= raw.keys():
        raise ValueError("invalid_artifact_manifest")
    actual = {}
    for member in root.iterdir():
        name = member.name
        if name.startswith(".") or member.suffix not in {".gguf", ".safetensors", ".json", ".txt", ".model", ".tiktoken", ".md"}:
            raise ValueError("unexpected_model_member")
        actual[name] = private_file(member)
    if set(actual) != raw.keys():
        raise ValueError("artifact_inventory_mismatch")
    return actual


def prepare(profile: str, manifest: Any) -> PreparedRuntime:
    row = keys(manifest, "schema backend directory files executable executable_sha256 license_file license quantization host port context layers kv_heads head_dim cache_bytes")
    backend = row["backend"]
    if (type(row["schema"]) is not int or row["schema"] != 1 or backend == "none"
            or backend not in PROFILES.get(profile, ()) or row["host"] != "127.0.0.1"):
        raise ValueError("invalid_runtime_profile")
    context, port = row["context"], row["port"]
    if type(context) is not int or context not in CONTEXTS or type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("invalid_context_or_port")
    dimensions = (row["layers"], row["kv_heads"], row["head_dim"], row["cache_bytes"])
    if any(type(value) is not int or not 1 <= value <= maximum for value, maximum in zip(dimensions, (256, 256, 1024, 4), strict=True)):
        raise ValueError("invalid_memory_dimensions")
    scalar(row["license"])
    quantization = scalar(row["quantization"])
    license_file = scalar(row["license_file"])
    executable = Path(row["executable"])
    directory = Path(row["directory"])
    if not directory.is_absolute() or not executable.is_absolute():
        raise ValueError("local_absolute_artifacts_required")
    executable = private_file(executable)
    runtime_sha = digest_value(row["executable_sha256"])
    model = private_dir(directory)
    directory_before = _fingerprint(model)
    paths = _tracked(model, row["files"], {license_file} if backend == "llama.cpp" else {license_file, "config.json"})
    tracked = dict.fromkeys((executable.parent, model, executable, *paths.values()))
    inventory = tuple((path, _fingerprint(path)) for path in tracked)
    if not executable.stat().st_mode & stat.S_IXUSR or file_digest(executable) != runtime_sha:
        raise ValueError("runtime_digest_or_mode_mismatch")
    for name, path in paths.items():
        if file_digest(path) != digest_value(row["files"][name]):
            raise ValueError("artifact_digest_mismatch")
    weights = sum(path.stat().st_size for path in paths.values() if path.suffix in {".gguf", ".safetensors"})
    if not paths[license_file].stat().st_size:
        raise ValueError("empty_license")
    artifact_sha = None
    if backend == "llama.cpp":
        if dimensions[3] != 2:
            raise ValueError("gguf_default_cache_requires_f16")
        supported = [path for path in paths.values() if path.suffix == ".gguf"]
        if len(supported) != 1 or any(path.suffix == ".safetensors" for path in paths.values()):
            raise ValueError("single_gguf_required")
        with supported[0].open("rb") as stream:
            header = stream.read(8)
        if header[:4] != b"GGUF" or len(header) != 8 or int.from_bytes(header[4:], "little") not in {2, 3}:
            raise ValueError("invalid_gguf_header")
        model = supported[0]
        artifact_sha = row["files"][model.name]
    else:
        if not weights or not any(path.suffix == ".safetensors" for path in paths.values()) or any(path.suffix == ".gguf" for path in paths.values()):
            raise ValueError("mlx_safetensors_required")
        if paths["config.json"].stat().st_size > 1024**2:
            raise ValueError("model_config_too_large")
        configuration = json.loads(paths["config.json"].read_text(encoding="utf-8"))
        if type(configuration) is not dict or configuration.get("auto_map"):
            raise ValueError("custom_model_code_denied")
    if _fingerprint(directory) != directory_before:
        raise ValueError("verified_artifact_changed")
    prepared = PreparedRuntime(profile, backend, executable, model, port, context, dimensions, weights,
                               artifact_sha, runtime_sha, quantization, inventory)
    prepared.assert_current()
    return prepared


def _evaluate(prepared: PreparedRuntime, host: Hardware, tuning: Tuning, accelerator: str,
              context: int, reserve: int) -> RuntimePlan:
    layers, heads, head_dim, cache_bytes = prepared.dimensions
    if tuning.kv_cache is None:
        head_bytes = head_dim * cache_bytes
    else:
        head_bytes = ((head_dim + 31) // 32) * KV_BLOCK_BYTES[tuning.kv_cache]
    kv = 2 * context * layers * heads * head_bytes
    # Keep a conservative full host estimate, even when tensors and KV are offloaded.
    required = (prepared.weights + kv) * 5 // 4 + 512 * MIB
    available = None if host.available_bytes is None else max(0, host.available_bytes - reserve)
    device_required = required if accelerator == "cuda" else 0
    free = max(0, host.nvidia[0][1] - 512 * MIB) if accelerator == "cuda" and host.nvidia else None
    supported = {
        "cuda": compatible("linux-nvidia", host),
        "metal": compatible("apple-silicon", host) and host.metal is True,
        "cpu": compatible("linux-cpu" if prepared.profile == "linux-nvidia" else prepared.profile, host),
    }[accelerator]
    if not supported:
        code = "profile_unavailable"
    elif host.memory_pressure:
        code = "memory_pressure"
    elif available is None:
        code = "memory_unknown"
    elif available < required:
        code = "low_memory"
    elif device_required and (free is None or free < device_required):
        code = "low_device_memory"
    else:
        code = "ready_estimate"
    gpu_layers = 999 if accelerator != "cpu" and prepared.backend == "llama.cpp" else 0
    argv: tuple[str, ...] = (str(prepared.executable), "--model", str(prepared.model), "--host", "127.0.0.1",
            "--port", str(prepared.port))
    if prepared.backend == "llama.cpp":
        argv += ("--ctx-size", str(context), "--n-gpu-layers", str(gpu_layers), "--parallel", "1",
                 "--log-disable", "--no-context-shift")
        if accelerator == "cpu":
            argv += ("--device", "none", "--no-kv-offload")
        if not tuning.mmap:
            argv += ("--no-mmap",)
        if tuning.kv_cache is not None:
            argv += ("--cache-type-k", tuning.kv_cache, "--cache-type-v", tuning.kv_cache)
            if tuning.kv_cache != "f16":
                argv += ("--flash-attn", "on")
    else:
        argv += ("--max-context", str(context))
    env = {"HF_HUB_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "NO_PROXY": "127.0.0.1"}
    if prepared.profile == "linux-nvidia":
        env["CUDA_VISIBLE_DEVICES"] = (host.cuda_selector or "0") if accelerator == "cuda" else ""
    ready = code == "ready_estimate"
    return RuntimePlan(prepared.backend, context, prepared.weights, kv, required, available, ready, code,
                       argv if ready else (), env, accelerator, gpu_layers, device_required, free,
                       prepared.context, tuning.kv_cache or "manifest",
                       tuning.mmap if prepared.backend == "llama.cpp" else None)


def plan_prepared(prepared: PreparedRuntime, host: Hardware, *, tuning: Tuning = Tuning(),
                  context: int | None = None, reserved_mib: int = 2048) -> RuntimePlan:
    prepared.assert_current()
    requested = prepared.context if context is None else context
    if requested not in CONTEXTS or requested > prepared.context or not 0 <= reserved_mib <= 65536:
        raise ValueError("invalid_tuning_limits")
    requested_context = prepared if requested == prepared.context else replace(prepared, context=requested)
    minimum = requested if tuning.minimum_context is None else tuning.minimum_context
    if minimum not in CONTEXTS or minimum > requested or tuning.kv_cache not in (None, *KV_BLOCK_BYTES):
        raise ValueError("invalid_tuning_limits")
    if prepared.backend == "mlx" and tuning != Tuning():
        raise ValueError("llama_tuning_requires_gguf")
    if tuning.kv_cache in ("q4_0", "q8_0") and prepared.dimensions[2] % 32:
        raise ValueError("quantized_cache_requires_block_alignment")
    accelerator = {"apple-silicon": "metal", "linux-nvidia": "cuda", "linux-cpu": "cpu"}[prepared.profile]
    lanes = (accelerator, "cpu") if tuning.allow_cpu and accelerator != "cpu" else (accelerator,)
    first = None
    for length in reversed(CONTEXTS):
        if not minimum <= length <= requested:
            continue
        for lane in lanes:
            decision = _evaluate(requested_context, host, tuning, lane, length, reserved_mib * MIB)
            if decision.ready:
                if lane != accelerator or length != requested:
                    return replace(decision, code="ready_fallback_estimate")
                return decision
            if first is None:
                first = decision
    assert first is not None
    return first


def plan(profile: str, host: Hardware, manifest: Any, *, reserved_mib: int = 2048,
         tuning: Tuning = Tuning()) -> RuntimePlan:
    return plan_prepared(prepare(profile, manifest), host, reserved_mib=reserved_mib, tuning=tuning)


def python_ready() -> bool:
    return sys.version_info[:2] == (3, 12)
