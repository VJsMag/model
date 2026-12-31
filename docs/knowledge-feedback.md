# Controlled knowledge feedback

The feedback store lives in the workstation's append-only decision journal and follows its owner-only storage, backup and reconciliation rules. A proposal is a candidate rule. The authenticated reviewer must have the evidence role and a different operator identity from the proposer. The workstation gets both identities from its trusted local operator configuration. The CLI has no actor override. The workstation administrator is responsible for binding operator identities to distinct humans and protecting the configuration and journal from unauthorized writes.

The lifecycle is **propose → inspect → review → stage → replay → activate**. Acceptance records a human decision. Activation is a separate explicit operation. A snapshot pins exact review IDs, its parent and its workstation scope. A superseding decision or loss of the reviewer's role suspends a rule even in an older snapshot. A source withdrawal, unavailable rights or a mismatch in the exact underlying evidence also suspends evidence-backed rules. If a task matches a suspended rule, the runner abstains. Rollback appends a selection event for an eligible ancestor and rechecks its rules against the current journal. All review and activation history remains local.

## Run the workflow

Use the workstation's existing approved source, claim, evidence and rights workflow. Load the collection with `load` before using the feedback runner. Source-backed rules refer to existing workstation binding IDs. Corrections can pick an approved binding only for an exact query and matching version. Procedures additionally require the exact software or equipment version, an independently reviewed technical fact, and evidence admitted as a reproduced test. Runtime presentation rechecks the workstation's index, view and quote scopes and the selected snapshot immediately before writing. [Workstation setup and catalog](local-workstation.md)

Put requests and results outside Git under an owner-only directory. The workstation prints opaque IDs and aggregate statuses. It writes review details, candidate text, citations and replay reports only to the private output paths supplied by the operator.

```sh
"$workstation" --root "$state" feedback propose --request "$private/proposal.json"
"$workstation" --root "$state" feedback inspect --request "$private/inspection.json" --output "$private/proposal-review.json"
"$workstation" --root "$state" feedback review --request "$private/decision.json"
"$workstation" --root "$state" feedback snapshot --request "$private/snapshot.json"
"$workstation" --root "$state" feedback replay --request "$private/replay.json" --output "$private/replay-result.json"
"$workstation" --root "$state" feedback activate --request "$private/activate.json"
"$workstation" --root "$state" feedback run --request "$private/task.json" --output "$private/answer.json"
```

| Operation | Exact JSON fields |
| --- | --- |
| `propose` | `kind`, `trigger`, `value`, nullable `version`, and `origin` (`human` or `model`). Optionally include `issue` with a tracked pattern code. |
| `inspect` | `proposal`. The output contains the candidate, review history and any supporting evidence currently permitted for local review. |
| `review` | `proposal`, `verdict`, `previous` review ID or null, `reason`. Verdicts are `accepted`, `rejected`, `unresolved_disagreement` and `outdated_evidence`. Supply the observed previous review ID when reconsidering a proposal. |
| `snapshot` | `reviews` with the full accepted review set, and `parent` with the active snapshot ID or null. Staging leaves the active selection in place. |
| `activate`, `rollback` | `snapshot`, `previous` active snapshot ID, `reason`. Null is the baseline. Rollback selects an ancestor. |
| `run` | `query`, nullable `version`, `candidate`, `frames`, `fps_numerator`, `fps_denominator`. Supply null for unused values. |
| `replay` | `before`, `after` snapshot IDs or null, and `cases`. Each case contains `id`, `task` using the run contract, expected `status`, nullable `domain`, `tool`, `binding` and `answer_digest`. Compute the optional digest with `vjsmag.evidence.stable_id(answer)`. |
| `observe` | `event` and `case` as 64-character opaque digest IDs, a short `pattern` code and `kind` (`recurring_error` or `knowledge_gap`). Use a distinct synthetic or private random identifier for each task case. |
| `status` | No request file. Use `--output` to inspect current and historical snapshot IDs, dispositions, outdated rules and issue counts. |

A report becomes recurring at two distinct case IDs. Repeated reports on one case remain visible without satisfying that threshold. Link a reviewed proposal to a tracked issue to see whether current feedback addresses it. The link does not certify resolution. The replay scores use the same live evidence for both snapshots. Exit 4 signals a prior passing case regressed, or a run withheld its candidate. Review the report before deciding whether to activate.

## How approved feedback is applied

| Kind | Effect |
| --- | --- |
| `correction` | Prioritizes the independently reviewed binding for the exact query and version. Returns the existing authorized passage and its citation. |
| `terminology` | Rewrites matching query terms in one pass for local FTS5 retrieval and specialist classification. Original evidence and quotes keep their spelling. |
| `convention` | Flags a matching editorial phrase in candidate prose and supplies the reviewed preference for human revision. Literal quotation validation retains original wording. |
| `procedure` | Selects the version-matched procedure and presents the bound tested evidence for review. The runner does not operate equipment. |
| `route` | Selects an allowlisted specialty. Conflicting applicable route rules abstain. |
| `tool` | Selects the allowlisted literal quote validator or the frame-delay calculator within a compatible specialty. The calculator requires typed inputs and reports an estimate. |

Candidate prose is validated against the current reviewed statement or exact passage. Quotations require a literal match. A match produces a review candidate, and the runner cannot write factual evidence, change model weights, issue editorial approval or publish. The private command uses the merged journal and its own bounded local dispatcher. Its domain names align with the pending expert-router interface. Broader orchestration integration and an independently judged private corpus remain open.

## Reproduce the synthetic replay

```sh
PYTHONHASHSEED=0 TZ=UTC uv run --offline --locked --no-sync \
  python -m vjsmag.feedback_benchmark
```

The example replays 23 fixed technical and editorial tasks against the same approved synthetic corpus. The cases include exact version selection, aliases, specialist routing, frame-delay estimates, original-language quotations, procedural review and a fabricated quotation. Across the same cases, passing outcomes rose from 5 to 23, routing from 17 to 23, tool selection from 8 to 23, and correct binding selection from 13 to 23. Eighteen cases improved and zero regressed. The withdrawal check withheld the affected answer. Rollback selected the still-authorized baseline and continued excluding the withdrawn source. These cases measure the reviewed feedback rules on a targeted repeat workload. Model generation and held-out editorial accuracy were unmeasured. [Synthetic scorecard](knowledge-feedback-results.json)
