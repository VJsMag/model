# Implementation tranche and outstanding acceptance

This is a synthetic-only draft, not an accepted model release. No issues are automatically closed.

| Issues | Initial implementation | Still required |
|---|---|---|
| 2 | Locked offline setup, CLI, v1 envelope, CI safeguards and shared Python–Rust byte tests | independent acceptance on the reviewed revision |
| 1, 3–4 | Synthetic pilot, evidence, local grants | independent security review, durable audit and revocation |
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
| 44 | [Synthetic interaction loop, taxonomy and rehearsal tests](interactive-av.md) | independent acceptance and rehearsal with an authorized installation |
 
No external requests are made by the demo. Drive interface is injected in tests; the optional read-only HTTPS metadata adapter requires an operator-provided OAuth token and root. No live Drive request was executed; no credentials or real folder IDs. Review the threat model before live data. The optional local model transport uses literal loopback, refuses redirects, caps response size, rejects unknown citation IDs, and marks generated text unverified; it cannot guarantee server isolation or artifact identity. Do not send sensitive inputs. No runtime was launched in the tests.
