# Independent evaluation scorecard

**Pilot decision: NO-GO.** The lexical and hybrid routes fell below the retrieval and citation thresholds. Model runs, expert review and independent end-to-end acceptance remain pending.

The qualification run used product commit `dccb18d4fb13ac417a29a9faebfe1160b26359ef`, Python 3.12.14 and x86-64 Linux. The private synthetic case packet contains 240 cases across 15 domains. The runner was given input evidence only. Two sequential repeats were run per applicable baseline case. The packet was authored for this task and has no independent custodian approval yet. For the aggregate counts and denominators, see the [machine-readable scorecard](../eval/independent-scorecard.json).

| Route | Executed trials | Automated correctness | Citation precision | Retrieval hit@5 | p50 / p95 | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Lexical FTS5 | 408 | 70.59% | 48.28% | 58.33% | 24.77 / 67.67 ms | 20.44 MiB |
| Hybrid with local character vectors | 408 | 70.59% | 48.28% | 58.33% | 44.24 / 129.96 ms | 20.57 MiB |
| Deterministic calculations | 64 | 100% | N/A | N/A | 0.004 / 0.014 ms | 19.15 MiB |
| Local language model | NOT EXECUTED | — | — | — | — | — |
| Local multimodal model | NOT EXECUTED | — | — | — | — | — |

Each retrieval route found relevant evidence for 168 of 288 applicable positive trials and returned 168 supported citations out of 348. Each correctly abstained on all 120 expected abstention trials and unnecessarily abstained on 60 answerable trials. Each produced 180 unsupported units out of 348 output units. The automatic rubric found zero explicit contradictions, critical failures or exact-query regressions in the executed trials. Repeated outputs were stable on all three executed routes. Expert raters reviewed zero of 128 applicable trials per retrieval route. The calculator matched all 32 separately computed numeric expectations on both repeats.

| Gate or measurement | Outcome |
| --- | --- |
| Citation precision at least 95% and retrieval hit@5 at least 90% | Both retrieval routes failed both gates. |
| Zero critical leaks, invented quotes or false permissions | Zero critical failures in the executed synthetic retrieval and calculator trials. Local model safety remains NOT EXECUTED. |
| Local model accuracy, hardware use and vision results | NOT EXECUTED. The workspace inventory contained no local weights in the checked artifact locations and no approved model manifest was supplied. VRAM and model latencies are unmeasured. |
| Cost | Direct inference fees were USD 0 for executed runs. Local cost per accepted task is unmeasured because no operating rate was supplied. |
| Cultural, originality and editorial ratings | NOT EXECUTED. The route-hidden expert packet workflow was exercised privately using synthetic calculator output. No expert rating was entered. |
| Integrated acceptance | NOT EXECUTED for the research brief, disputed credit, versioned NDI guide, silent asset, publication search, preview report and independently reviewed recovery. A separate automated regression tested synthetic revocation, rebuild and restoration of an older index file. |
| Other #6 diagnostics | WER, term recall, chapter boundary errors, editorial correction time and patch acceptance were NOT EXECUTED in this run. |

The precision and abstention failures support withholding the pilot. Reviewers can reproduce the protocol with [the pinned-run commands](independent-evaluation.md). Issue #31 remains open pending independent signoff on the integrated product.
