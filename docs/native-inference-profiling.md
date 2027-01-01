# Local llama.cpp profiling

The workstation planner supports Apple Silicon with Metal, Linux with one NVIDIA card, and Linux CPU with a compatible, hash-pinned llama.cpp build. The benchmark uses only built-in synthetic text. It runs the native `/health`, `/tokenize` and streaming `/completion` interfaces, so the pinned build must support those endpoints and the arguments emitted by `runtime-plan`. Run the workstation's existing approved-model procedure before supplying any model. [Workstation setup and manifest](local-workstation.md)

## Reproduce the run

Run after the repository's locked Python 3.12 setup:

```sh
PYTHONHASHSEED=0 TZ=UTC uv run --offline --locked --no-sync \
  python -m vjsmag.native_profile --repeats 10
```

The Python baseline times FTS5 retrieval, the evidence gate, prompt serialization and output validation on four fixtures. It also compares three complete preflights against one preflight followed by three verified plans. The 32 MiB generated artifact is an inert hashing fixture. The paired measurements alternate order and include the initial verification in the reuse result. Both paths use the same SHA-256 implementation and are checked for equal plans. OS file-cache state is uncontrolled.

On a single-user workstation with OS-level network isolation that permits only local loopback, stage owner-only manifests for the approved reference artifact and quantized variant. Use the same reviewed llama.cpp build for both. Supply the correct layer count, KV head count and equal K/V head dimensions. Each manifest's context is an upper bound. Example Linux CPU sweep:

```sh
umask 077
uv run --offline --locked --no-sync python -m vjsmag.native_profile \
  --profile linux-cpu --isolated-host --repeats 3 --timeout 120 \
  --manifest "$private/reference.json" --manifest "$private/quantized.json" \
  --reference 1 --prefix-reuse > "$private/native-sweep.json"
```

Use `--profile apple-silicon` or `--profile linux-nvidia` on the corresponding isolated hardware with its build. The flag attests to isolation already in place. The runner binds the child to IPv4 loopback, uses a temporary working directory and minimal environment, and makes requests only to that loopback port. The operator is responsible for a trusted executable and isolation of the launcher and its children. The server is stopped after each context. Keep the report private until it has been reviewed for publication because the artifact and runtime digests identify the versions under test.

| Setting | What the sweep isolates |
| --- | --- |
| Weight quantization | Supply eligible local GGUF variants as separate manifests. The SHA-256 identifies the exact artifact and the GGUF file-type code records its declared quantization family. A file-type code may describe a mix of tensor types. Attribute accuracy deltas to quantization only for variants of the same upstream revision, with the same model conversion and evaluation setup. |
| KV precision | The default sweep uses f16. Repeat with `--kv-cache q8_0` or `--kv-cache q4_0` for a build supporting Flash Attention and those quantized formats on the selected backend. The planner checks 32-element alignment. The cache estimate uses 64, 34 or 18 bytes per block including scales. KV memory also scales with context, layers, KV heads and the two K/V tensors. Mixed attention layouts, asymmetric K/V dimensions and architectures whose geometry cannot be established are outside this sweep. |
| Context reuse | Each run includes streaming requests with prefix reuse disabled. `--prefix-reuse` primes and then repeats the identical synthetic prompt in the same slot. Compare server-reported prompt evaluation and TTFT. This is a best-case reuse workload. No private prompts or persisted slot cache are used. |
| Context | Each process handles one of 4096, 8192 and 16384 tokens. The harness tokenizes its padding and question separately, fills 90% of the context with token IDs, and leaves room for 96 generated tokens. Above-limit or low-memory configurations return an explicit unexecuted row. |
| GPU offload | CUDA uses the selected device and its independent VRAM budget. Metal uses unified memory. The planner requests full offload when the estimates fit and uses zero GPU layers on the authorized CPU fallback. A pinned build may ignore an accelerator request or have unsupported kernels. Confirm actual placement on the workstation before comparing backends. Partial-layer offload needs backend measurements of tensor placement and transfer cost. |
| Memory mapping | The default uses the validated build's mmap behavior. Repeat with `--no-mmap`. A fresh process measures startup including health polling. Record OS cache conditions for a separate cold-storage comparison. RSS includes mapped resident pages. The preflight does not discount mapped weights or enable memory locking. |

The native report records process startup to readiness, HTTP tokenization, first streamed content (TTFT), client generation latency and server-reported decode tokens per second. It samples Linux process high-water RSS or macOS process RSS. On CUDA it samples NVIDIA per-process VRAM where the driver exposes it. Sampled peaks can miss short spikes. An unavailable value is null. A host-pressure guard stops the child if pressure is signaled or available host memory falls below 512 MiB. Runtime failures produce bounded codes. The workstation's extractive response is the fallback when the planned inference route is unavailable.

Accuracy is exact one-field answer plus the correct synthetic citation on four fixture tasks. Reference deltas compare matching contexts, backend requests, KV precision, mmap settings and runtime SHA. The per-artifact context delta uses its shortest successful context. Repeated inputs measure run-to-run behavior and do not expand coverage. This raw completion test cannot establish editorial or production quality. Exit 4 indicates that a requested native sweep has failed or unexecuted rows. No prompt text, raw completion, artifact path, device UUID or runtime stderr is written to the report.

## Recorded run

[Raw synthetic measurements](native-inference-profile.json) cover the Python baseline and artifact hashing on Linux x86-64. Across ten paired sweeps, three context plans took a median 116.363 ms when each rehashed the fixture and 39.060 ms when they shared the verified inventory. The p95s were 183.906 ms and 42.059 ms. Across 40 fixture requests, FTS5 retrieval p95 was 1.676 ms, prompt preparation p95 was 0.007 ms, and output validation p95 was 0.038 ms. The workstation had no staged approved GGUF artifacts or llama.cpp server and reported no CUDA device. CPU inference metrics, including model startup, tokenizer latency, decode throughput, TTFT, peak inference memory and accuracy degradation, are **NOT EXECUTED**. Metal and CUDA benchmarks are **NOT EXECUTED**. Synthetic HTTP tests exercise tokenization, streaming, reuse and response validation. The measured savings concern artifact preflight I/O. They do not establish a native hot-path bottleneck or justify a new Rust binding.
