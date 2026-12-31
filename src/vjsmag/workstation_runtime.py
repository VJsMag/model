"""Workstation hardware preflight and pinned local runtime plans."""

from __future__ import annotations

from dataclasses import dataclass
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


def hardware() -> Hardware:
    system, arch = platform.system(), platform.machine().lower()
    total = available = None
    metal = None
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
        if arch == "arm64":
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
            # A container's limit can be below the values exported by /proc.
            cap = Path("/sys/fs/cgroup/memory.max")
            if cap.is_file() and (ceiling := cap.read_text(encoding="ascii").strip()).isdecimal():
                used = int(Path("/sys/fs/cgroup/memory.current").read_text(encoding="ascii").strip())
                total = min(total or int(ceiling), int(ceiling))
                available = min(available or total, max(0, int(ceiling) - used))
        except (OSError, UnicodeError, ValueError, IndexError):
            pass
        smi = shutil.which("nvidia-smi")
        if smi and (output := _probe([smi, "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"])):
            results = []
            for line in output.splitlines()[:32]:
                whole, separator, free = line.partition(",")
                if separator and whole.strip().isdecimal() and free.strip().isdecimal():
                    results.append((int(whole) * MIB, int(free) * MIB))
            nvidia = tuple(results)
    return Hardware(system, arch, total, available, metal, nvidia)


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

    def diagnostic(self) -> dict:
        return {"backend": self.backend, "context": self.context, "weight_bytes": self.weight_bytes,
                "kv_bytes": self.kv_bytes, "estimated_required_bytes": self.required_bytes,
                "available_budget_bytes": self.available_bytes, "ready": self.ready, "code": self.code}


def _tracked(root: Path, raw: Any, required: set[str]) -> tuple[dict[str, Path], int]:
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
    for name, path in actual.items():
        if file_digest(path) != digest_value(raw[name]):
            raise ValueError("artifact_digest_mismatch")
    return actual, sum(path.stat().st_size for path in actual.values() if path.suffix in {".gguf", ".safetensors"})


def plan(profile: str, host: Hardware, manifest: Any, *, reserved_mib: int = 2048) -> RuntimePlan:
    row = keys(manifest, "schema backend directory files executable executable_sha256 license_file license quantization host port context layers kv_heads head_dim cache_bytes")
    backend = row["backend"]
    if (type(row["schema"]) is not int or row["schema"] != 1 or backend == "none"
            or backend not in PROFILES[profile] or row["host"] != "127.0.0.1"):
        raise ValueError("invalid_runtime_profile")
    context, port = row["context"], row["port"]
    if type(context) is not int or context not in {4096, 8192, 16384} or type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("invalid_context_or_port")
    dimensions = (row["layers"], row["kv_heads"], row["head_dim"], row["cache_bytes"])
    if any(type(value) is not int or not 1 <= value <= maximum for value, maximum in zip(dimensions, (256, 256, 1024, 4), strict=True)):
        raise ValueError("invalid_memory_dimensions")
    scalar(row["license"])
    scalar(row["quantization"])
    license_file = scalar(row["license_file"])
    executable = Path(row["executable"])
    directory = Path(row["directory"])
    if not directory.is_absolute() or not executable.is_absolute():
        raise ValueError("local_absolute_artifacts_required")
    executable = private_file(executable)
    if not executable.stat().st_mode & stat.S_IXUSR or file_digest(executable) != digest_value(row["executable_sha256"]):
        raise ValueError("runtime_digest_or_mode_mismatch")
    model = private_dir(directory)
    paths, weights = _tracked(model, row["files"], {license_file} if backend == "llama.cpp" else {license_file, "config.json"})
    if not paths[license_file].stat().st_size:
        raise ValueError("empty_license")
    argv: tuple[str, ...]
    if backend == "llama.cpp":
        supported = [path for path in paths.values() if path.suffix == ".gguf"]
        if len(supported) != 1 or any(path.suffix == ".safetensors" for path in paths.values()):
            raise ValueError("single_gguf_required")
        with supported[0].open("rb") as stream:
            header = stream.read(8)
        if header[:4] != b"GGUF" or len(header) != 8 or int.from_bytes(header[4:], "little") not in {2, 3}:
            raise ValueError("invalid_gguf_header")
        gpu = "999" if profile == "linux-nvidia" or profile == "apple-silicon" and host.metal else "0"
        argv = (str(executable), "--model", str(supported[0]), "--host", "127.0.0.1",
                "--port", str(port), "--ctx-size", str(context), "--n-gpu-layers", gpu, "--parallel", "1", "--log-disable")
    else:
        if not weights or not any(path.suffix == ".safetensors" for path in paths.values()) or any(path.suffix == ".gguf" for path in paths.values()):
            raise ValueError("mlx_safetensors_required")
        if paths["config.json"].stat().st_size > 1024**2:
            raise ValueError("model_config_too_large")
        configuration = json.loads(paths["config.json"].read_text(encoding="utf-8"))
        if type(configuration) is not dict or configuration.get("auto_map"):
            raise ValueError("custom_model_code_denied")
        # Use a reviewed, hash-pinned launcher in the MLX environment. It must enforce this prepared context.
        argv = (str(executable), "--model", str(model), "--host", "127.0.0.1", "--port", str(port),
                "--max-context", str(context))
    layers, heads, head_dim, cache_bytes = dimensions
    kv = 2 * context * layers * heads * head_dim * cache_bytes
    required = (weights + kv) * 5 // 4 + 512 * MIB
    available = host.available_bytes
    if profile == "linux-nvidia":
        # The command is pinned to one GPU. Budget the card independently from host RAM.
        free = host.nvidia[0][1] if host.nvidia else None
        available = min(free, max(0, available - reserved_mib * MIB)) if free is not None and available is not None else None
    elif available is not None:
        available = max(0, available - reserved_mib * MIB)
    expected = compatible(profile, host) and (backend != "mlx" or host.metal is True)
    ready = bool(expected and available is not None and available >= required)
    code = "ready_estimate" if ready else "profile_unavailable" if not expected else "memory_unknown" if available is None else "low_memory"
    env = {"HF_HUB_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "NO_PROXY": "127.0.0.1"}
    if profile == "linux-nvidia":
        env["CUDA_VISIBLE_DEVICES"] = "0"
    return RuntimePlan(backend, context, weights, kv, required, available, ready, code, argv, env)


def python_ready() -> bool:
    return sys.version_info[:2] == (3, 12)
