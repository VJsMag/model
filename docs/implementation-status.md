# Implementation tranche and outstanding acceptance

This is a synthetic-only draft, not an accepted model release. No issues are automatically closed.

| Issues | Initial implementation | Still required |
|---|---|---|
| 1–4, 39 | CLI, envelope, pinned evidence and reviews, phase-specific grants, bounded specialist and export, Rust experiment | independent security review, durable audit and revocation, locked development/CI, Rust tests |
| 5, 9 | taxonomy precedence | safe YAML/Markdown corpus parser, date/author/asset joins, pinned publication parity |
| 6, 31 | scorer, synthetic vertical slice and 60 development regression examples | 60+ independent held-out cases, blind reviewers, full pilot and rollback |
| 7, 32 | scoped inventory, read-only Drive metadata adapter, pagination, candidate CSV and diff | live authorized metadata verification and content extraction, private wave reconciliation, durable admission |
| 8, 14 | Git blob reader and include references | pinned website dependency graph, repair history and validated deployment evidence |
| 10 | approved-only ephemeral FTS5 | persistent partitions, measured retrieval/reranker baseline, verified citations after retractions |
| 11 | allowlisted aggregate metrics | persistent retention, resource enforcement, instrumentation |
| 12, 13 | extractive fallback and opt-in loopback adapter | sandboxed process, approved artifact hash and runtime, queue/cancel budgets, actual weights and benchmarks |
| 15–18 | local action grants, proposal brief, exact quote check, draft revision | component rights, full editorial workflows, corrections and human evaluation |
| 19–23 | version, signal, credit, guide and timeline contracts | primary source verification, complete catalogues and local media pipeline |
| 24–25 | approved graph edges and accent-folded FTS | content graph from reviewed corpus, search UI baseline and 30 judged cases |
| 26–27 | inert HTML/XML structural checks | isolated build and browser reader journeys |
| 28 | signal diagnostic primitives | actual cleared image/OCR and multimodal evaluation |
| 29 | manual allowlist snapshot diff | review queue and measured alert quality |
| 30 | hosted path denied | documented isolated public-only design and cost/replay simulations |
| 33 | checksum preservation primitives | matched authorized archive manifests and corroborated identity |
 
The demo runs offline. Drive tests inject a synthetic client. The optional read-only HTTPS metadata adapter requires an operator-provided OAuth token and root. The optional specialist uses literal loopback and selects evidence IDs for excerpts reconstructed from current, trusted evidence. Its tests use mocked responses. See the [threat model](threat-model.md) for deployment prerequisites and remaining isolation work.
