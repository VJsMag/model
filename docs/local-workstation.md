# Local workstation distribution

VJs Mag runs locally with Python 3.12 and SQLite FTS5. The distribution includes a dependency-free Rust 1.75 executable with a bounded UTF-8 byte interface. The Python retrieval and evidence paths remain usable without a model. The optional runtimes are provisioned separately. [#37](https://github.com/VJsMag/model/issues/37) · [#56](https://github.com/VJsMag/model/issues/56)

## Choose a profile

| Profile | System | Optional runtime | Local verification |
| --- | --- | --- | --- |
| [Apple Silicon](../packaging/workstation/apple-silicon.json) | Native arm64 macOS and an FTS5-enabled Python 3.12 | llama.cpp with Metal or MLX | Configuration, memory arithmetic and MLX protocol tested with mock inputs. Physical Mac, Metal and MLX execution unmeasured. |
| [Linux CPU](../packaging/workstation/linux-cpu.json) | Linux x86-64 or aarch64 and an FTS5-enabled Python 3.12 | CPU llama.cpp | Linux x86-64 clean build and install are covered by the smoke procedure. Native Linux aarch64 and inference unmeasured. |
| [Linux NVIDIA](../packaging/workstation/linux-nvidia.json) | Linux with a compatible NVIDIA driver and a locally provisioned CUDA llama.cpp executable | llama.cpp on the first visible NVIDIA GPU | NVIDIA probing and budget policy are covered by the profile logic. GPU and CUDA execution unmeasured. |

Treat 16 GiB CPU, 32 GiB unified memory and 64 GiB or GPU machines as planning categories. Availability is sampled at runtime. macOS reports memory from `sysctl` and `vm_stat` and probes Metal through System Profiler. Linux uses `/proc/meminfo`, a cgroup cap where readable, and `nvidia-smi` for NVIDIA memory. Missing data stays unknown. A macOS Python running under Rosetta reports the wrong architecture for the Apple Silicon profile.

## Provision and install offline

On a provisioning machine, obtain Python 3.12 with FTS5, uv 0.13.9 and, for building, Rust 1.75.0 with the native system linker. Use reviewed installers or existing local caches and verify their provenance. On macOS use native arm64 packages and the locally installed Command Line Tools. Linux installers can use their host's preprovisioned Python, Rust and linker. The build host and install host must match the bundle OS and architecture. The installed distribution requires Python and uv during installation. It includes the native executable and needs no Rust toolchain at runtime.

Prepare locked build tools using the repository's [offline development instructions](../README.md). Then build from a clean pinned checkout with the dependencies already cached. The helper applies offline mode to uv and Cargo, verifies their versions, builds a universal Python wheel and host-native executable, and writes a manifest with the source commit and artifact SHA-256 values.

```sh
umask 077
private="$HOME/.vjsmag-workstation"
mkdir -p "$private"
chmod 700 "$private"

export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never
uv sync --locked --no-build-isolation
python3.12 tools/workstation_bundle.py build --repo . --output "$private/bundle"
```

Record the printed manifest digest through a trusted channel. Run the installer from a trusted source checkout. If using the bundled copy on another host, verify the manifest digest and the installer's hash before executing it. Installation uses the verified wheel with `uv pip install --offline --no-index --no-deps`, probes FTS5 and the native executable, and publishes the launcher only after those checks succeed. Install into a fresh prefix with an owner-only parent. The launcher uses the Python 3.12 interpreter selected at installation.

```sh
python3.12 tools/workstation_bundle.py install --bundle "$private/bundle" \
  --prefix "$private/install" --manifest-sha256 "$approved_manifest_sha"
workstation="$private/install/vjsmag-workstation"
```

An interrupted install leaves the destination unpublished. Retry with the same fresh prefix or remove only orphaned `.workstation-install-*` staging directories after checking that no install is active. The installer never overwrites an existing prefix. For upgrades, install side by side and keep the previous launcher until checks pass. The native executable accepts `--self-test` or `--check-utf8 <maximum-bytes>` with bounded bytes on standard input and status-only output.

## Initialize private state and load knowledge

Create state outside every Git checkout. Use a private, local volume and owner-only directories and files. Configure a trusted roster of reviewer identities under the OS account. The examples use fictional identities. IDs here represent humans already authenticated by the local operator. The code checks the configured reviewer role. This is a single-account trust boundary.

```sh
cp packaging/workstation/apple-silicon.json "$private/workstation.json"
chmod 600 "$private/workstation.json"
state="$private/state"
"$workstation" --root "$state" init --config "$private/workstation.json"
"$workstation" --root "$state" doctor
```

On Linux choose `linux-cpu.json` or `linux-nvidia.json`. To start with a separately approved current decision journal, add `--approved-journal "$approved_decisions_sqlite" --journal-sha256 "$approved_journal_sha"` at initialization. Use a closed, checkpointed private export whose digest and currency an operator has verified. Continue rights updates in the workstation's authoritative journal. A copied journal does not receive later changes from another system.

Use the existing `DecisionJournal` API to admit source revisions, exact evidence, claims, human reviews, rights components and grants. An evidence reviewer establishes support. The rights reviewer uses `bind --approval "$private/approval.json"` to associate the exact claim and evidence with the applicable component. The reviewer's JSON has `claim` and `component` objects with `namespace`, `identifier` and `revision`, plus `evidence_id`. The bound evidence must support the current claim, and the component must belong to the same current source revision. Binding alone grants no use. Use separately granted `index`, `view` and `quote` as applicable. Configure the rights scope with platform `local-workstation` and the matching purpose, territory and article. Explicit attribution conditions and restrictions require separate review. The workstation does not resolve them automatically.

A catalog is a JSON array of binding IDs. `load` requires all listed bindings to be authorized for indexing and viewing. Search uses the local on-disk FTS5 cache. Claims and citation metadata are taken from the live journal. Full passages require `citation`, and preparing a draft also requires quotation rights. The search corpus changes only when the operator loads or rebuilds it. Source, claim, reviewer or grants becoming invalid makes an old cache fail closed.

```sh
"$workstation" --root "$state" load --catalog "$private/approved-bindings.json"
"$workstation" --root "$state" search --query-file "$private/query.txt" --output "$private/matches.json"
"$workstation" --root "$state" citation --selection "$private/selected-bindings.json" --output "$private/citations.json"
"$workstation" --root "$state" draft --selection "$private/selected-bindings.json"
"$workstation" --root "$state" draft-list
"$workstation" --root "$state" draft-view --id "$draft_id" --output "$private/draft-review.json"
```

Inspect the generated private files locally. The selection file is a JSON array of binding IDs. Draft queue entries store references only. The draft view rechecks permissions and marks the result for human review. Once an operator writes a private review copy, subsequent withdrawal blocks new views but cannot retract a copy already delivered. Delete invalidated copies using your local records procedure. Query text, source titles, excerpts and drafts stay out of CLI logs. Commands print aggregate results and opaque IDs. The optional `serve-status` endpoint serves a startup diagnostic snapshot at `http://127.0.0.1:8765/health` by default. It checks the loopback host header and serves no evidence or inference routes. Run `doctor` again for current resource and index status. Exit 2 indicates invalid input, 3 indicates denied access and 4 indicates unavailable resources or a cache that requires recovery.

Use the multimodal commands to search reviewed documentation alongside cleared visual and timed metadata. The commands keep a separate rights-scoped SQLite partition with optional precomputed vectors. [Multimodal indexing and retrieval](multimodal-index.md)

## Optional local inference

Use a privately staged, approved runtime binary or launcher and model artifacts already on disk. Pin every model file and the runtime executable with SHA-256. Establish the license and any use limits before admitting a model. The manifest declares schema `1`, `backend`, absolute `directory`, `files` as name-to-digest mapping, absolute `executable`, `executable_sha256`, `license_file`, `license`, `quantization`, loopback `host`, `port`, `context`, `layers`, `kv_heads`, `head_dim` and `cache_bytes`. Only the approved files may be present in the model directory. Use owner-only permissions for it, the executable, manifest and model files.

```sh
"$workstation" --root "$state" runtime-plan --manifest "$private/runtime.json" \
  --command-output "$private/runtime-command.json"
```

The plan checks artifact hashes, format, OS and accelerator compatibility before emitting a command. It accepts context sizes 4096, 8192 and 16384. Estimates assume one request at a time and include 25% implementation headroom plus 512 MiB overhead. The planner withholds 2 GiB from measured host availability and checks CUDA VRAM separately, with another 512 MiB device reserve. Apple Silicon uses the host budget for unified memory. Memory pressure, missing artifacts and unavailable budgets can leave the workstation in extractive retrieval mode.

- For llama.cpp, use a reviewed `llama-server` executable or a reproducible build from an approved local source tree. The plan supplies an absolute local GGUF, one inference slot, the bounded context, disabled context shifting, disabled logging and IPv4 loopback binding. CPU and CUDA capabilities depend on the pinned build. Declare `cache_bytes=2` for the default f16 KV cache. To opt in to fallback, use `--allow-cpu-fallback` or `--minimum-context 4096`. At each context the planner tries the preferred accelerator and then an authorized CPU option before reducing context. `--kv-cache` explicitly selects f16, q8_0 or q4_0 and `--no-mmap` requests ordinary weight loading. Re-run the planner before launch and use the fresh command file only if preflight succeeds. See the [native inference profiling guide](native-inference-profiling.md) for formulas, supported builds and benchmark commands.
- For MLX, use an isolated arm64 Python environment with an independently reviewed, platform-specific requirements lock and all wheels already cached. Install with `uv pip install --offline --no-index --find-links "$approved_wheelhouse" --require-hashes -r "$approved_mlx_lock" --python "$mlx_python"`, and install the verified VJs Mag wheel there with `--no-deps`. Pin an owner-only launcher that executes that Python with `-I -m vjsmag.workstation_mlx "$@"`. The adapter accepts only local model files, disables remote code trust and applies the planned context cap to tokenized prompts plus the generation budget.
- Start any inference server only on a disconnected or separately network-isolated workstation using the reviewed arguments and environment. The planner verifies files and prepares a command. It does not impose an OS network sandbox on third-party programs or launch them automatically. Keep private evidence in the workstation CLI. The bundled draft workflow uses authorized extractive evidence and sends no text to either inference server.

## Back up and recover

Protect state and backup volumes with OS ownership and permissions. If protection while logged out, shared-disk access, or disk theft matters, use an encrypted local volume such as FileVault or LUKS. The tool does not add its own encryption. Backups contain the configuration, evidence and rights journal, catalog and draft references. Weights, exports and the rebuildable index are excluded. Exported review copies need separate handling.

```sh
"$workstation" --root "$state" backup "$private/backup"
"$workstation" --root "$state" recover-index
```

A backup uses SQLite's online backup API and prints the digest of a completion manifest. Store the digest separately. If the cache is corrupt or stale, `recover-index` rebuilds from current journal decisions. A restored state starts quarantined. Reconcile it against an independently confirmed current, closed journal export, with a SHA-256 from the authority that maintained withdrawals and corrections. The current journal must contain the restored journal's complete prefix. Use a fresh destination if power loss interrupts restoration. If current authority records are unavailable, leave the restored copy quarantined and have reviewers re-admit material into a fresh state.

```sh
"$workstation" --root "$private/restored" restore "$private/backup" --manifest-sha256 "$backup_sha"
"$workstation" --root "$private/restored" reconcile --current-journal "$current_authority_db" \
  --journal-sha256 "$current_authority_sha"
"$workstation" --root "$private/restored" recover-index
```

## Verification

Run the locked Python and Cargo checks from a clean checkout, then build twice in distinct scratch directories and compare the bundle manifests. Install one bundle into a fresh prefix, initialize a new private state and run `doctor`. The workstation tests include interruption before the install commit, missing or tampered artifacts, low and unknown memory, unsafe binding, indexing vs quoting, corrupt indexes and recovery under withdrawal. Hardware performance, model loading, OOM behavior and cold/warm inference are release tests outside this packaging change.

The clean Linux x86-64 run used source commit `a9b46e2146176fa513e6ab3dfc1a99089f6e00bd`, Python 3.12.14, SQLite 3.53.1 and Rust 1.75.0. Two builds produced the same bundle manifest SHA-256, `5a323285973af0e3f51b58cf50f2ceb95f3d0cd15889b1368bdee106035d2986`. The real install passed the startup probes and a synthetic binding, search, citation, draft, backup and reconciliation workflow. Recovered state withheld a draft after its source was withdrawn. The locked test suite passed 101 Python tests and 159 subtests, plus both Rust tests.
