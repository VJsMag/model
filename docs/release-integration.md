# Local release integration report

**The release candidate is NO-GO for an editorial pilot.** The offline synthetic demonstration runs on the reviewed base, and the five requested workflows run together in a pinned scratch probe with the projection dependency. The trusted gateway stack is still under review. Retrieval quality, runtime isolation and independent end-to-end acceptance block release.

The audit inspected all 53 issues, 32 remote branch heads and 21 open PRs at the 31 December 2026 snapshot. The reviewed base was `5ef4c8febed4716501114fd59bde7791462506d9`. CI status and Git ancestry were used independently of issue states. The branch-protection API returned 403 for this integration token. No branch protection, required check, website or existing PR was changed. The audit leaves #1 and #31 open. [Issue-by-issue matrix](release-issue-matrix.md) · [Pinned test inventory](release-validation.md)

## Interface status and review order

| Interface | Reviewed base and pending work |
| --- | --- |
| Python, envelope, byte boundary | Main contains the Python 3.12 lock, FTS5 baseline, Rust 1.75 byte boundary and repository guard. [Foundation #57](https://github.com/VJsMag/model/pull/57) |
| Evidence, rights, correction memory | Main contains exact claim revisions, provenance, scope-specific rights, and the append-only decision journal. The demo records an artist-credit correction and invalidates a dependent draft. The article and workstation PRs both extend the journal. [Evidence #59](https://github.com/VJsMag/model/pull/59) · [Article #80](https://github.com/VJsMag/model/pull/80) · [Workstation #84](https://github.com/VJsMag/model/pull/84) |
| Policy, retrieval and local gateway | Main uses its extractive baseline. The trusted authority, persistent index, citation verification and isolated benchmark adapter in #61 and #62 are merged into the still-open #58 stack. A dry Git comparison of #58 with main conflicts in `src/vjsmag/gateway.py`, `tests/test_runtime.py`, `README.md` and `docs/implementation-status.md`. [Orchestration #58](https://github.com/VJsMag/model/pull/58) · [Retrieval #61](https://github.com/VJsMag/model/pull/61) · [Benchmark #62](https://github.com/VJsMag/model/pull/62) |
| Technical domains | Main supplies exact VJ software scopes and a signal graph. The scratch probe invokes the existing performance, projection, interactive art, filmmaking and operations implementations through their fixture APIs. Their PRs remain separate. [Software #63](https://github.com/VJsMag/model/pull/63) · [Signal graph #64](https://github.com/VJsMag/model/pull/64) · [Performance #68](https://github.com/VJsMag/model/pull/68) · [Projection #69](https://github.com/VJsMag/model/pull/69) · [Interaction #71](https://github.com/VJsMag/model/pull/71) · [Film #73](https://github.com/VJsMag/model/pull/73) · [Operations #77](https://github.com/VJsMag/model/pull/77) |
| Editorial, discovery and evaluation | Cultural and archive work in #65 precedes #76 and #78. Commissioning #78 precedes fact checking #79 and article reviews #80. Public discovery #81 precedes publishing diagnostics #82. Evaluation #83 depends on #58. The dry comparison of #80 and #84 conflicts in `src/vjsmag/decision_journal.py`. [Culture #65](https://github.com/VJsMag/model/pull/65) · [Commissioning #78](https://github.com/VJsMag/model/pull/78) · [Discovery #81](https://github.com/VJsMag/model/pull/81) · [Publishing #82](https://github.com/VJsMag/model/pull/82) · [Evaluation #83](https://github.com/VJsMag/model/pull/83) |

The orchestration owner needs to reconcile the gateway conflict against the accepted journal and software/signal contracts, then re-run revocation, fallback, model-budget and publication-denial checks on the reviewed revision. The editorial and workstation owners need a joint journal contract review before either dependent result can stand in for the integrated product. Projection and the other specialist PRs can be reviewed and tested individually. Real publication parity remains dependent on #9 and a clean pinned Jekyll build.

## Offline demonstration

Run from a locked, clean model checkout. The default CLI enters a trusted-code demonstration process with socket creation, subprocess dispatch and native library loading through `ctypes` denied by an audit hook.

```sh
python -m vjsmag.release_demo > release-demo.json
```

| Requested slice | Observed |
| --- | --- |
| Sourced technical answer | The fictional exact release 2.4.0 yields a cited NDI slate receiver procedure. The record carries a source revision, heading and exact offsets. Unknown software releases and statements lacking review produce no answer. |
| AV systems diagnosis | The synthetic 60000/1001-to-60 route returns `requires_converter` with `frame_rate_mismatch`, port and link citations, a supported-mode verification step and a rollback instruction for the rig-plan copy. |
| Projection calculation | The reviewed-base executable reports NOT EXECUTED because #69 is pending. With the pinned projection module in a scratch probe, an 8 m axial distance and 1.6 m/m ratio yield a 5.000 ± 0.067 m image, 2.8125 m height and 384 px/m horizontal density under the stated planar assumptions. |
| Artist-credit correction | The event-source correction supersedes the older credit, cites the correction notice and invalidates one dependent draft. Scratch article replay also rejected stale approval after an accepted correction and after rollback. |
| Reviewable editorial brief | A proposal-only brief holds the exact evidence citation and unresolved research questions. The scratch commissioning evaluator matched 20 of 20 synthetic cases. |

The default demonstration also denies cached hits after withdrawal, returns zero hits from a fresh search, hides the withdrawn locator, removes the software answer, rejects an oversized result budget and rejects a retrieval limit above the cap. A stub that would fail on any transport call confirms the private local-model path stays extractive. The hosted destination is denied and the brief exposes no publishing action. The five synthetic scorer cases pass. That small fixture score has no standing as release acceptance.

For a reproducible candidate comparison, use a local clone containing the pinned objects for #58, #68, #69, #71, #73, #77 and #80. Fetch the exact corresponding PR refs in advance if needed. No website clone, private imports or network are needed during the probe.

```sh
PYTHONPATH=src python -m tools.release_probe specialists --repo /path/to/local/model > specialist-probe.json
PYTHONPATH=src python -m tools.release_probe gateway --repo /path/to/local/model > gateway-probe.json
```

The specialist probe adds explicitly selected library files from the pending heads to a disposable package rooted in main. It loads the pending article-stack journal so commissioning and article contracts can run, and the AV operations stack's graph extension so its fixtures use their declared contract. The gateway probe runs separately with the pinned #58 package and the four accepted journal files. The source pins and module lists are in [the probe driver](../tools/release_probe.py). These probes are compatibility evidence. Their temporary packages are discarded and no open-PR code is included in this branch. The candidate specialist probe matched 36 VJ rehearsals, 39 AV incidents and 20 filmmaking scenarios, and ran 11 interaction scenarios. The projection calculations and results are synthetic estimates.

The candidate gateway probe ran 17 authority, journal and resource tests with zero skips. The journal bridge invalidated a persistent citation immediately after a quotation grant was withdrawn. The persistent gateway also went from one presented citation to zero after source withdrawal. The benchmark resource tests exercised bounded dispatch, retry, cancellation, limits and content-free telemetry with simulated workers. These checks cover named local paths under the Python guard. The guard does not isolate arbitrary third-party or native processes. A separate Bubblewrap network-namespace probe failed at UID-map setup with a read-only filesystem. Full isolated model inference and hosted egress resistance on a provisioned workstation therefore remain unverified.

## Offline measurement and release gates

The scratch gateway ranker ran 100 development queries per mode. Lexical, hybrid and graph hit@5 were 66.67%, 88.89% and 77.78%. Citation precision was 100% among returned citations in that ranking fixture. The separate retrieval-answer benchmark accepted 8 of 19 executed attempts at each configured 4k, 8k and 16k context limit. Each configuration produced three critical citation-rubric failures, one each in creative coding, editorial reasoning and source-grounded writing. These were citations on cases requiring abstention. They are separate from the authorization-revocation test results.

The independent-evaluation branch's 240-case qualification reports 48.28% citation precision and 58.33% hit@5 for both lexical and hybrid retrieval against gates of 95% and 90%. The packet and results were synthetic and have no independent custodian approval yet. Expert ratings, real research-to-draft acceptance, physical rehearsal, and the pinned publication corpus and preview verification are pending. [Qualification scorecard](https://github.com/VJsMag/model/blob/dc7146c54a0c9a7e1951b2677f9abd031d1befb3/docs/independent-scorecard.md)

**Actual local model benchmarks were NOT EXECUTED.** The available environment was Linux x86-64. No approved model manifest or weights were available in the checked artifact locations, and no NVIDIA or Apple Silicon device was present. The 4k, 8k and 16k settings above apply to CPU retrieval-only baselines. There is no measured model latency, TTFT, throughput, VRAM or OOM recovery. Live Drive, live equipment, real media and website deployment were outside this run.

Before deciding again, integrate the independently reviewed stack and shared journal updates, reproduce zero critical citation and authorization failures, attain both quality thresholds, and run independent expert and technical acceptance with approved inputs on the selected workstation. Preserve the exact product, policy, corpus and runtime pins across those checks.
