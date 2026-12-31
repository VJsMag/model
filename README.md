# VJs Mag Intelligence

Local-first editorial, VJ domain and publishing engineering intelligence. VJsMag/website is authoritative.

Python 3.12 is the primary language for ML, orchestration, evaluation and evidence. Rust is reserved for profiled native acceleration. Evaluate PyTorch, Transformers, llama.cpp, MLX-LM and vLLM behind a provider-neutral interface; SQLite FTS5 is the first retrieval baseline. No weights or private research in Git.

## Offline development

From this checkout, without downloads:

```sh
PYTHONPATH=src python -m vjsmag doctor --offline
PYTHONPATH=src python -m unittest discover -s tests -v
cargo test --locked --manifest-path native/Cargo.toml
```

The Python tests also support pytest when installed. Packaging requires the pinned build backend in pyproject.toml; runtime has no third-party dependencies.

See [architecture epic #1](https://github.com/VJsMag/model/issues/1) and [bootstrap #2](https://github.com/VJsMag/model/issues/2). No automatic publication, external inference, training, or production website changes. Synthetic tests only; real corpus admission, sandbox enforcement and runtime benchmarks are pending.

See the [independent evaluation workflow](docs/independent-evaluation.md) and [pilot scorecard](docs/independent-scorecard.md).

## Synthetic pilot

```sh
PYTHONPATH=src python -m vjsmag demo
```

The demo exercises lexical retrieval, a cited extractive candidate, revocation and hosted denial. For authorized local Drive metadata inventory, use the `DriveMetadata` adapter with a separately issued read-only OAuth token and exact root in a private environment; never put tokens or metadata in Git or CI. This adapter does not download file contents. The opt-in loopback specialist accepts operator-cleared queries and public evidence. It selects evidence IDs for excerpts that remain candidates for human review. See the [threat model](docs/threat-model.md) for the trust boundaries. See the [implementation status](docs/implementation-status.md) for all outstanding acceptance requirements.
