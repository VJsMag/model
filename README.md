# VJs Mag Intelligence

Independent local-first editorial, VJ domain and publishing engineering intelligence. The authoritative publication remains VJsMag/website.

## Engineering direction

Python 3.12 is the primary language for ML, orchestration, evaluation and evidence workflows. Rust is the preferred native acceleration language when profiling demonstrates a benefit; use PyO3 for integration. Evaluate PyTorch, Transformers, llama.cpp, MLX-LM and vLLM behind a provider-neutral interface. SQLite FTS5 is the initial retrieval baseline. No model weights or private research belong in Git.

## Work plan

See [architecture epic #1](https://github.com/VJsMag/model/issues/1) and [bootstrap #2](https://github.com/VJsMag/model/issues/2). Implement on separate branches with tests and reviewable pull requests. Preserve existing issue dependencies. Use synthetic fixtures until source access and rights are approved. No automated publication, external inference of private data, training or production website changes.

Status: initial repository bootstrap; implementation and benchmarks pending.
