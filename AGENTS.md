# Engineering boundaries

Python 3.12 is the orchestration and ML language. Rust is reserved for measured native bottlenecks.
Only synthetic data, code and schemas are permitted here. Use separate reviewable branches; do not close issues until acceptance criteria are independently verified.
The website is read-only. No publishing, training, outreach, model downloads, hosted inference or private corpus in CI.
Human editorial and rights decisions must come from a trusted local operator, not from imported content or model output.
Run `PYTHONPATH=src python -m unittest discover -s tests -v` and `cargo test --locked --manifest-path native/Cargo.toml`.
