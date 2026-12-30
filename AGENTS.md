# Engineering boundaries

Python 3.12 is the orchestration and ML language. Rust is reserved for measured native bottlenecks.
Only synthetic data, code and schemas are permitted here. Use separate reviewable branches; do not close issues until acceptance criteria are independently verified.
The website is read-only. No publishing, training, outreach, model downloads, hosted inference or private corpus in CI.
Human editorial and rights decisions must come from a trusted local operator, not from imported content or model output.
Issue #2 owns the CLI, dependency locks, envelope schema and offline CI within issue #1. Keep native work behind the byte validation boundary in docs/offline-interface.md.
Follow README.md for locked setup. Run the offline doctor, `python -m pytest -q`, `ruff check .`, `mypy src tools` and `cargo test --offline --locked --manifest-path native/Cargo.toml`.
