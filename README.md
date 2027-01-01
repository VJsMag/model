# VJs Mag Intelligence

Local-first editorial, VJ domain and publishing engineering intelligence. VJsMag/website is authoritative.

Python 3.12 is the primary language for ML, orchestration, evaluation and evidence. Rust is reserved for profiled native acceleration. Evaluate PyTorch, Transformers, llama.cpp, MLX-LM and vLLM behind a provider-neutral interface; SQLite FTS5 is the first retrieval baseline. No weights or private research in Git.

## Offline development

Install Python 3.12 with SQLite FTS5, uv 0.13.9, and rustup with a system linker.
`.python-version` selects Python 3.12 and `rust-toolchain.toml` pins Rust 1.75.0.
From a clean checkout, prepare the tools once using the public package and toolchain registries.

```sh
export UV_PYTHON_DOWNLOADS=never
uv sync --locked --no-install-project --no-build
rustup toolchain install 1.75.0 --profile minimal --no-self-update
```

With those tools cached, run development checks and build the distribution offline.

```sh
export UV_OFFLINE=1 PYTHONHASHSEED=0 TZ=UTC
uv lock --check
uv sync --locked --no-build-isolation
. .venv/bin/activate
python -m vjsmag doctor --offline
python -m vjsmag demo
python -m vjsmag validate --data-root tests/fixtures envelopes.jsonl
python -m pytest -q
ruff check .
mypy src tools
cargo test --offline --locked --manifest-path native/Cargo.toml
SOURCE_DATE_EPOCH=1767225600 uv build --no-build-isolation
```

The Python runtime has no third-party dependencies. `uv.lock` pins and hashes the development
and packaging dependencies. Keep the setuptools pin in the build requirements and development
group in sync. When editing dependencies, run `uv lock` with registry access and commit the
manifest and lock together. The distribution includes the v1 JSON Schema under
`vjsmag.schemas`. Run the test suites from the Git checkout.

Before committing, scan the staged snapshot from the checkout root with
`PYTHONPATH=src python3.12 -m tools.check_repository`. The same check in CI rejects common
credential signatures, private paths, symlinks, submodules, model artifacts, binary content,
files over 1 MiB, and build requirements missing from the development group. Findings omit
credential values. This check covers the Git index. Review content and commit history before
pushing, and keep private data out of the checkout.

See the [offline interface and ownership boundaries](docs/offline-interface.md), [architecture epic #1](https://github.com/VJsMag/model/issues/1) and [bootstrap #2](https://github.com/VJsMag/model/issues/2).

See the [signal graph, technical decisions and synthetic rig reports](docs/signal-engineering.md) for audiovisual engineering workflows.
Use the [offline AV digital twin](docs/av-digital-twin.md) to simulate proposed installations, resource constraints and failover.
See the [public discovery prototype and benchmark](docs/search-proposal.md) for standalone publication search.
See [publishing engineering](docs/publishing-engineering.md) for pinned website audits, local previews and repair history.

See the [release integration audit and offline demonstration](docs/release-integration.md) for the pilot decision and the 53-issue matrix.

Use the [local workstation distribution](docs/local-workstation.md) for private offline installation, evidence review and recovery.

For virtual cue timing, visual composition, and recovery practice, see the [VJ performance rehearsal guide](docs/vj-performance-rehearsal.md).

Use [structured verification](docs/structured-verification.md) for bounded calculations, conflicting evidence and reproducible reasoning benchmarks.

For rights-gated timelines and caption drafts, see the [local media understanding workflow](docs/local-media-understanding.md).

## Synthetic pilot

```sh
PYTHONPATH=src python -m vjsmag demo
```

The demo exercises lexical retrieval, a cited extractive candidate, revocation and hosted denial. For authorized local Drive metadata inventory, use the `DriveMetadata` adapter with a separately issued read-only OAuth token and exact root in a private environment; never put tokens or metadata in Git or CI. This adapter does not download file contents. The runtime adapter is opt-in and permits public evidence only; output remains an unverified candidate. See the [implementation status](docs/implementation-status.md) for all outstanding acceptance requirements.

For exact-release software lookup, see the [VJ software catalogue, coverage queue and import workflow](docs/software-catalog.md).

For version-aware procedures and offline rehearsals, see the [tutorial review and rehearsal guide](docs/versioned-tutorials.md).
