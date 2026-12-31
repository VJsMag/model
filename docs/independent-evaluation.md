# Independent evaluation and pilot acceptance

This harness covers model issues #6, #31 and #54. It uses the repository's offline retrieval and local benchmark adapters on the trusted-orchestration integration branch. Assessments made with it apply to the pinned product revision, input packet, policy and runtime. [#6](https://github.com/VJsMag/model/issues/6) · [#31](https://github.com/VJsMag/model/issues/31) · [#54](https://github.com/VJsMag/model/issues/54)

## Case custody

The public development packet has five synthetic cases. The separate owner-only qualification packet has 240 newly authored synthetic cases, 16 per domain. It covers VJ performance, creative coding, interactive art, projection mapping, LED systems, video engineering, synchronization, filmmaking, color, audio, audiovisual art history, editorial writing, source governance, discovery and media. It includes 60 adversarial cases, 32 numeric cases and four image cases. The private prompts, reviewer keys and answers are outside Git and CI. The qualification run hid the reviewer keys from the execution process. An external custodian and expert signoff are still required for independent release evidence.

For an independent review, have a custodian keep the held-out packet away from people implementing or tuning the routes. Freeze code and policy before releasing the case inputs to the operator. Supply synthetic or separately authorized evidence only. Keep the judgment packet and review attestations in a separate owner-only directory; give the runtime read access only to the input packet and seal. Generate new cases or use a new independently held packet after tuning on a prior release result.

The `freeze` command rejects cross-split case IDs, normalized identity and alias collisions, source IDs, source revisions, image digests, duplicate normalized text and shared nine-word sequences found in prompts, passages and answer text. Declare work, artist, product-family and alias groups, including renamed identities and equivalent products. This check covers the supplied development and held-out inventories. The custodian must verify declarations, review close paraphrases and audit other model inputs or prior runs separately. The qualification setup caught a development pseudonym that normalized to a technical term in the candidate packet. The case was rewritten before freezing.

The private packet format uses three JSON files:

| File | Contents |
| --- | --- |
| `inputs.json` | Case records containing `id`, `domain`, `prompt`, `query`, `version`, `documents`, `operation`, `operands` and `image`. A document names its label, immutable source revision and precise locator. Private and revoked records carry metadata only and their `body` must be null. The optional image is a bounded base64 PNG. |
| `gold.json` | One judgment per case with `id`, `risk`, `exact_query`, `abstain`, `relevant`, `facts` and `forbidden`. Use whole expected factual units and corroborated citation labels. Document alternatives when adjudicating legitimate paraphrases. Keep critical canaries out of the input packet. |
| `groups.json` | Lists for `works`, `artists`, `product_families` and `aliases`. Use stable identifiers consistently across development manifests. Include the prior development suites used to tune the route. |

Use the [development packet](../eval/independent-development) for examples. The runner accepts owner-only file paths outside Git. Store any private approved artifact manifest and raw transcripts there as well.

## Run and score offline

Use the repository's Python 3.12 environment. The Git worktree must be clean. The scoring product SHA appears in the sanitized scorecard. The seal pins the code revision, policy files and the input, judgment and split-manifest contents.

```sh
export PYTHONPATH=src TZ=UTC PYTHONHASHSEED=0
python -m vjsmag.independent_eval freeze --development "$dev" --held "$held" \
  --author "$author_id" --output "$private/seal.json"

for route in lexical hybrid calculator local_language local_multimodal
do
  python -m vjsmag.independent_eval run --seal "$private/seal.json" \
    --inputs "$held/inputs.json" --route "$route" --operator "$operator_id" \
    --repeats 2 --output "$private/$route.json"
done

python -m vjsmag.independent_eval score --seal "$private/seal.json" \
  --inputs "$held/inputs.json" --gold "$held/gold.json" \
  --transcripts "$private/lexical.json" "$private/hybrid.json" "$private/calculator.json" \
  "$private/local_language.json" "$private/local_multimodal.json" > "$private/scorecard.json"
```

The lexical route uses the scoped SQLite FTS5 index. The hybrid route uses the same index and its normal hybrid ranking with deterministic character-trigram vectors. The vectors require no weights and provide a reproducible hybrid baseline. The calculator route supports named, bounded arithmetic with explicit units. The qualification packet's numeric labels were computed separately using rational arithmetic as a reference. Retrieval examples build and query per-case evidence groups. Their timings include index setup and query, so they characterize case execution on this host.

To measure a local model, pass `--artifact` with an approved local manifest meeting the [benchmark runtime contract](local-model-benchmark.md). The route checks artifact and license digests and uses the existing offline sandbox. Language runs apply to text inputs. Multimodal runs apply to image inputs. The harness will report unsupported combinations or an unavailable model as `NOT EXECUTED`. Local model comparisons inherit the runtime's hardware, sandbox and supported-family limits. Model output remains a private review candidate.

## Expert review and release decision

For a review run, select `--repeats 1` and generate a route-hidden private packet with `review-packet --seal ... --inputs ... --transcript ... --output ...`. The packet supplies the prompt, result, relevant runtime context and citations in shuffled order. Share packets only with approved expert reviewers. Keep case authors and runtime operators separate from reviewers. Expert judgment applies to both text and visual tasks.

- Cultural accuracy covers credits, transliteration, historical chronology, attribution and the distinction between artist testimony and interpretation.
- Originality covers evidence of independent artistic or editorial treatment, proximity to references, and unsupported imitations or attributions.
- Editorial judgment covers quotation context, translation, work and author identity, completeness, relevant dissent and clear uncertainty.
- Technical correctness covers units, assumptions, source revision, verifiable behavior, justified limits and conservative abstention. Reject unsupported compatibility, rigging, electrical and safety claims.

The operator supplies a separate owner-only approval record with `seal_sha256`, `custodian`, `reviewers` and `independently_accepted`. Reviewer files carry `seal_sha256`, `run_sha256`, `reviewer`, `blind_route` and rows with `case_id` and a `checks` object of named pass/fail dimensions. Score them with `--approval` and `--reviews`. The CLI binds decisions to the exact run and enforces declared separation of roles. The workstation owner is responsible for authenticating the humans behind these local attestations. An automated score alone never approves rights or editorial work. Optional `--acceptance` supplies an independently reviewed end-to-end record. Bind it to the same seal with `seal_sha256` and an approved `reviewer`. Each item in `workflows` provides `workflow`, `status` and an `evidence_sha256` commitment to the privately reviewed record. The evidence should include the command, outcome, denied behavior, costs, review and recovery. An unexecuted item carries a null evidence digest.

Citation precision divides relevant retrieved citation labels by all emitted citations, including duplicates. Citation coverage is the share of cases requiring citations that receive at least one valid relevant citation. Retrieval hit@5 and micro recall count ranked evidence independently of the answer. The scorer compares whole factual units with expected ones. Additional unsupported units count against the answer. Confirmed hallucination counts are limited to explicit contradictions or planted false content matched by the rubric. Human review remains necessary to detect factual errors beyond these checks. A correct abstention has no claims or citations. Report its precision, recall and unnecessary-abstention rate on their own denominators. Unknown denominators are null.

Report p50/p95 using nearest-rank percentiles. Local baseline memory is process high-water RSS. Model RSS and VRAM use the isolated worker measurements when available. Amounts for nonexistent measurements are null. Direct inference fees are zero for executed local work. Optionally estimate local cost per accepted task with `--hourly-usd`; the estimate multiplies timed execution by a supplied rate and divides by fully accepted trials. It excludes expert labor and equipment purchases.

Release gates require 95% citation precision, 90% retrieval hit@5, no exact-query regression and zero critical failures. Missing required runs, missing expert review, missing independent signoff, or an unsafe result blocks the pilot. The synthetic rollback test revokes a source, rebuilds the index, restores an earlier index file and checks that permissions still prevent stale retrieval. Before closing #31, independently run the real research brief, disputed credit, versioned NDI guide, silent asset, publication search and preview workflows on the integrated product. Record evidence, denial, costs, review and recovery on the same release revision. See the [scorecard](independent-scorecard.md) for what was executed.
