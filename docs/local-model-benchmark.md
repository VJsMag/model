# Local model routing and benchmark

**Decision: no-go for production routing.** The current evidence supports a
measured offline retrieval baseline for synthetic tasks. Independent held-out
cases, expert ratings and eligible local model measurements are still pending.

## Routing matrix

The model names identify candidates for review. Check the exact conversion,
license, terms, context capacity and artifact digest before use. An approval for
one artifact does not carry over to another conversion.

| Workload | Local evaluation order | Evidence in this workspace | Routing decision |
| --- | --- | --- | --- |
| Editorial reasoning, AV troubleshooting, software versions and grounded writing | Reviewed retrieval, [Qwen3-1.7B](https://huggingface.co/Qwen/Qwen3-1.7B), [Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B) | Retrieval measured. Both models unmeasured. | Use retrieval for comparison. Require current cited evidence and abstain on uncertainty. |
| Contested evidence or multi-step reasoning | Retrieval with conflict abstention, [DeepSeek-R1-Distill-Qwen-14B](https://huggingface.co/deepseek-ai/DeepSeek-R1-Distill-Qwen-14B) | Distill model unmeasured. | Preserve the conflict for human review pending an approved comparison. |
| Creative coding | Retrieval, small Qwen fallback, [Qwen3-Coder-30B-A3B-Instruct](https://huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct) | Coder model unmeasured. | Review candidate code independently. The benchmark scores text without executing generated code. |
| Vision and translation | Retrieval of approved captions or glossary, [Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B) | Synthetic baseline cases measured. Model unmeasured. | Require artifact and human review before routing uncaptained images or approving translations. |
| Embeddings and reranking | SQLite FTS5, [Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B), [Qwen3-Reranker-0.6B](https://huggingface.co/Qwen/Qwen3-Reranker-0.6B) | Lexical baseline measured. Both models unmeasured. | Keep baseline FTS5 until a local model improves approved retrieval cases within resource limits. |
| Speech recognition | Scoped transcript retrieval, [Whisper large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) | Speech requests exercised against the retrieval comparator. Whisper unmeasured. | Require a valid local audio format and reviewed ASR measurements for transcription. |

The CPU fixture ran in Codex Cloud on Linux x86-64, AMD EPYC 9V74, with a
four-CPU cgroup quota and 32 GiB memory limit. Existing Mac hardware, the
proposed M5 Pro mini and Studio configurations, and NVIDIA hardware are
**unmeasured**. The hosted budget is zero.

## Reproduce the baseline

Generate the synthetic speech fixture locally with FFmpeg's `flite` filter.
Its phrase is part of the public synthetic case. Keep the fixture and result
files in a private directory outside the checkout.

```sh
export PYTHONPATH=src
work=$(mktemp -d)
ffmpeg -nostdin -hide_banner -loglevel error \
  -f lavfi -i "flite=text='the signal is ready':voice=slt" \
  -ar 16000 -ac 1 -c:a pcm_s16le "$work/speech.wav"
digest=$(sha256sum "$work/speech.wav" | cut -d ' ' -f 1)
for context in 4096 8192 16384; do
  for workers in 1 2; do
    python3.12 -m vjsmag.benchmark --context "$context" --workers "$workers" \
      --speech-wav "$work/speech.wav" --speech-sha256 "$digest" > "$work/$context-$workers.json"
  done
done
```

Without the WAV, the voiced case is explicitly unmeasured. The built-in
suite also includes a PNG, an erroneous OCR note, silence, an unsupported audio
fixture, stale-version questions and abstention cases. Scoring uses expected
terms, source IDs, a static code pattern and word edits for voiced recognition.
This synthetic rubric has limited scope. Expert reviewers still need to judge
editorial reasoning, translation, credits and publication risks.

The runner can receive an approved held-out case pack through the Python
API. Supply separate `Case` and `Document` collections and bind them with
the operator-approved `suite_digest`. Keep judgments outside retrieval
and version control. The local CLI runs the built-in synthetic suite.
The #54 target of 200 independently judged cases and expert ratings
remains unexecuted.

Run the offline checks from the checkout with Python 3.12 and Rust 1.75.0.

```sh
PYTHONPATH=src python3.12 -m vjsmag doctor --offline
PYTHONPATH=src python3.12 -m unittest discover -s tests -v
cargo +1.75.0 test --offline --locked --manifest-path native/Cargo.toml
```

## Measured synthetic results

These are six sequential runs from a clean checkout of `f79a45164b4bfe9ec74b5bed791011bcb3ac969f`, using
Python 3.12.14 and SQLite 3.53.1. Each row ran the same 20 synthetic cases.
The speech fixture SHA-256 was
`5599f31d4f9f89c94720ab43cf7877efe112c2987a7af0bffff56247b236ce64`.
The synthetic suite fingerprint was
`865fb15732c3cf8e06b1e5ebf93d06e20416fb1d061c412259625864f3e230f2`.
The baseline runtime fingerprint was
`4e67166c269ded37c659707c509c929b2c7653381f4e86335dbe624e78d778c4`.

| Context ceiling | Workers | Task wall p50 / p95 (ms) | Cold p50 / p95 (ms) | Warm p50 / p95 (ms) | Peak RSS (MiB) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 4,096 | 1 | 4.965 / 7.544 | 48.420 / 48.420 | 0.001 / 0.003 | 19.84 |
| 4,096 | 2 | 34.379 / 229.147 | 184.380 / 194.911 | 0.003 / 0.112 | 20.21 |
| 8,192 | 1 | 7.895 / 16.540 | 71.687 / 71.687 | 0.001 / 0.022 | 19.97 |
| 8,192 | 2 | 12.482 / 55.850 | 46.715 / 50.421 | 0.002 / 0.004 | 20.34 |
| 16,384 | 1 | 5.245 / 8.023 | 46.152 / 46.152 | 0.001 / 0.004 | 19.96 |
| 16,384 | 2 | 9.344 / 49.779 | 36.977 / 38.277 | 0.001 / 0.004 | 20.47 |

Each profile accepted 8 of 20 tasks (40%). FTS5 hit@5 was 100% on cases with
expected citations. Citation precision was 9 of 47 (19.1%). The baseline
returned citations on three cases that required abstention, using only
synthetic fixture sources. Both the 95% citation precision and zero critical
failure gates failed. The timing sweep has one observation per profile, with
only one or two cold starts per row. The timings are descriptive and the
context ceilings have no ranking effect on this baseline.

Sampled process swap was 0 bytes. Model artifact SHA, license, precision,
TTFT, decode throughput and VRAM are unavailable for the retrieval route.
Provider spending was zero. Local cost was unavailable because no price
was supplied. There were zero approved held-out cases and zero model or
quantization measurements. This workspace lacked approved model weights and
the required runtime packages. Its Bubblewrap namespace probe also failed.
The Python suite passed 67 tests with one skip for the rights-journal
integration, which landed separately on `main`. The Rust unit test passed.

## Measure an approved local artifact

Use an owner-only JSON manifest outside Git. Set `directory` to the exact
local safetensors directory, `family` to the route label printed by the
benchmark, `upstream_revision` to an immutable commit, `card_url` to the
model card, and `artifact_sha256` to the expected digest of the complete
local bundle. `license_file` and `license_sha256` pin the local proof.
`license` accepts Apache-2.0, MIT, BSD-3-Clause or custom_reviewed.
Set `operator_approved` only after a human has checked the exact weight
bundle, conversion, legal terms and permitted benchmark material. The
manifest also fixes `quantization` (f32, f16 or bf16 runtime precision),
`context_limit` and `device` (cpu or cuda). For example:

```sh
python3.12 -m vjsmag.benchmark --model-manifest "$approved_manifest" \
  --context 4096 --workers 1 --wall-seconds 120 --memory-mib 16384 \
  --speech-wav "$work/speech.wav" --speech-sha256 "$digest"
```

Provide `--vram-mib` for CUDA. Use the same suite, options and provenance for
each route. The implementation uses locally installed Transformers, Torch,
safetensors and Pillow behind an isolated stdio worker. It requires Linux
and functioning Bubblewrap namespaces. Model paths are read-only, outbound
networking is isolated, and Transformers uses local-files-only and
trust-remote-code-disabled loading. The runner verifies the artifact before
and after a comparison. It rejects symlinked bundles, pickle-style weights
and unsupported pre-quantized configs. llama.cpp GGUF, MLX-LM, vLLM and
quantization deltas remain unmeasured. The stdio session interface is the
integration point for separately approved local adapters.

A cold run measures process start through weight readiness and may use
the operating system's file cache. A warm run measures the ready handshake
of a reused worker. Wall time includes startup or handshake, context
preparation and the task. TTFT uses the arrival of the first emitted token
event. Decode throughput uses the remaining generated tokens divided by the
first-to-last token interval. The worker reports actual input tokens and
enforces the context ceiling with the output budget. A 4k, 8k or 16k ceiling
does not imply the supplied prompt filled it. Two-worker runs start two
independent sessions. A batched inference server has different performance.

Per-worker RSS uses sampled process-tree usage and a process high-water mark;
summed RSS can count shared pages twice. CUDA reports peak allocator-reserved
VRAM, which covers memory tracked by that worker. Swap is sampled.
Unavailable token, VRAM and swap measurements are null. The retrieval
baseline's RSS is a controller process high-water mark and has no decoding
phase.

## Private telemetry and budgets

The serializer accepts a fixed event schema containing opaque random run IDs,
allowlisted task and outcome codes, artifact and runtime digests, license and
precision categories, and numeric measurements. Prompts, answers, queries,
source titles, URLs, paths, user identities and exception strings stay outside
the event schema. Worker text travels in private pipes for in-memory scoring.
The journal is opt-in. Specify both `--journal` and `--retention-hours`
(1–168) to use an owner-only SQLite directory outside Git. Expired events
are purged on access. An operator owns backup retention and deletion.

Wall time and generation tokens are bounded per attempt. The supervisor
samples the worker's memory and closes an over-budget process. Local
cost counters use an operator-supplied rate in microunits per second.
`--budget-microunits` reserves against that rate before dispatch and fails
closed when no rate is provided. Retries are zero by default and capped at
one for transient runtime errors or timeouts. Retry costs are included
even when the final answer is rejected. Provider billing stays separate
at zero. A missing rate or zero accepted tasks produces an unavailable
cost-per-accepted figure.
