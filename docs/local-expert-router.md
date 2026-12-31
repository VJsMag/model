# Local expert routing

The router provides seven application-level specialists. It uses a hierarchical classifier, a bounded evidence registry and one optional shared local model service. The specialists use jurisdiction-specific journal permissions and never load model weights themselves. The default route is deterministic and offline. Results remain evidence candidates for human review. [#37](https://github.com/VJsMag/model/issues/37) · [#39](https://github.com/VJsMag/model/issues/39) · [#51](https://github.com/VJsMag/model/issues/51)

## Routing and evidence

| Family | Specialists | Examples of admitted tasks |
| --- | --- | --- |
| Live systems | VJing, AV engineering, projection mapping | Rehearsal plans, routing diagnosis, documented estimates, evidence checks |
| Creative production | Filmmaking, creative coding | Capture and post-production references, shader diagnosis and workflow planning |
| Editorial research | Audiovisual art history, journalism | Programme attribution, chronology, quotation checks and brief preparation |

`Request` carries a bounded question and an optional exact version. Classification uses deterministic cue weights to distinguish families and specialties. It then identifies intent within each clause. The reported confidence is a routing heuristic. Explicit separators and qualified conjunctions decompose cross-domain inputs. A tied, sparse, overlong or unsupported request abstains. The default caps are four tasks, three leading subjects per task, 12 unique evidence bindings and an 8 KiB serialized response.

Each registered expert declares supported intents, eligible source kinds, a confidence floor and a minimum number of independent sources. The default minimum is one. The registry maps search terms to exact workstation evidence bindings; the journal provides the statement, source revision, locator and current index and view permissions. Registry tags and model replies cannot create evidence or grant rights. The router rechecks its evidence snapshot before each optional handoff and again before returning the candidate. A changed or withdrawn binding clears the response. Unsupported topics, missing evidence and unavailable specialists produce structured abstentions.

When multiple records purport to answer the same subject, the router checks all admitted candidates before model dispatch. An exact shared statement can carry multiple citations. Different statements or competing versions trigger `expert_disagreement`. Use a version-specific request when the version is known. Catalog maintainers must use the same subject key for comparable assertions, since this check cannot infer semantic equivalence across unrelated keys. A multi-part answer is withheld if any required task cannot be completed. An estimate task can retrieve reviewed figures, units and assumptions. This router does not derive new engineering calculations.

## Operator CLI

Use an [initialized workstation](local-workstation.md) with a human-approved evidence catalog. Place the registry, question and output in an owner-only directory outside Git with owner-only file permissions. Each registry row has `binding_id`, `domain`, `subject`, `terms` and `intents`. Use the names in `expert_routing.Domain` and `Intent`. For example, an AV engineering row might use the subject `sync_reference`, terms such as `genlock` and `reference`, and intents `explain` and `verify`. The binding must already be in the workstation catalog. Use version labels as recorded in the evidence journal.

```sh
python -m vjsmag.experts --root "$state" --registry "$private/experts.json" \
  --query-file "$private/question.txt" --output "$private/expert-candidate.json"
```

Add `--version 2.1` to enforce an exact version when appropriate. The output contains each section's family, domain, intent, confidence and cited statements. The console reports status and counts. Keep editorial signoff in the workstation review workflow.

For optional shared-model selection, use a verified loopback runtime from the workstation guide. Create an owner-only approval file with `port`, `model`, an aware ISO `expires` timestamp and `public_commitments` for explicitly cleared public facts. Use `expert_local.fact_commitment` to calculate the pin for each exact typed fact, including its citations and binding IDs. A serialized fact object from a reviewed candidate yields the same pin with `sha256(workstation_files.encode(fact_object)).hexdigest()`. Pass the file with `--model-approval "$private/shared-model.json"`. This is a separate operator approval for transmitting those statements to the local model process. An existing journal view grant alone cannot activate the model. The same service and in-flight slot are used across all tasks and domains, so there is no per-specialist model load.

The model receives the fixed application task labels and committed statement text with temporary numeric IDs. It never receives the raw question, locator, source URL or internal binding IDs. It can reorder previously authorized facts with numeric IDs. Unrecognized or duplicate IDs and free-form claims are discarded. Evidence conflicts are resolved before dispatch. One in-flight request is allowed, and a timed-out request cannot admit a second request until the first exits. The caller checks the request deadline and the adapter uses the loopback transport limits. A timed-out process may still be unwinding; the route does not use arbitrary tools or schedule retries. The operator is responsible for provisioned runtime isolation and verifying the artifact. The loopback adapter uses the accepted main interface; the pending orchestration changes in #58 still need their own integration review.

## Reproduce the benchmark

```sh
export PYTHONHASHSEED=0 TZ=UTC
python -m vjsmag.expert_benchmark > expert-results.json
```

The benchmark runs the same 72 synthetic queries and journal in a separate process for each strategy, three times per strategy. The single agent uses the same overlap ranking, leading-subject rule, evidence source and execution limits across the whole question. It has no specialist classification or decomposition. The specialist uses the same retrieval rules within its routed sections. Routing accuracy requires exact agreement with the annotated ordered domains, including a no-route decision when expected. Response quality requires a cited exact expected subject set for answerable queries and abstention on a designated negative. The report also counts subject precision, recall and exact abstention reasons. Latency includes classification, both evidence checks and result construction, with fixture seeding outside the timed interval. Peak RSS covers each process including fixture setup. These counts describe the synthetic fixture set and require independent evaluation before use as a release gate.

## Results

The clean Linux x86-64 run used Python 3.12.14 and the source revision recorded in the [aggregate scorecard](../eval/local-expert-router-results.json). The cases include 43 explicit single-domain queries, 14 explicit cross-domain queries, eight paraphrase probes and seven expected abstentions.

| Metric | Single agent | Expert router |
| --- | ---: | ---: |
| Exact routing accuracy | N/A | 65/72 |
| Response quality | 55/72 (76.4%) | 65/72 (90.3%) |
| Explicit cross-domain response quality | 6/14 | 14/14 |
| Correct abstentions | 5/7 | 7/7 |
| Paraphrase response quality | 1/8 | 1/8 |
| Subject precision / recall | 86.8% / 82.5% | 100% / 91.3% |
| Latency p50 / p95 | 0.98 / 4.07 ms | 3.23 / 8.82 ms |
| Process peak RSS | 15.38 MiB | 15.62 MiB |

Both strategies returned the same outcomes across three repeats. Most paraphrases omit explicit domain cues and were outside the specialist classifier's confident coverage. The router withheld those answers. The benchmark supports the routing and abstention behavior on this synthetic suite. It did not measure review quality on independently held-out editorial material.

**Actual local model inference was NOT EXECUTED.** The checked workspace had no approved model artifacts. The latency and memory figures cover CPU orchestration, SQLite evidence access and candidate construction. They include no model load, accelerator memory, token throughput or time-to-first-token. Mocked loopback tests verified shared dispatch, public-commitment gating, invalid-response handling and the timeout path.

The clean source verification passed the locked dependency check, repository guard, Ruff, mypy, 227 Python tests, 264 subtests and both Rust tests. Two unrelated optional graphics-compiler tests were skipped. The wheel built offline and the installed CLI passed a synthetic two-specialist query against a private workstation journal.
