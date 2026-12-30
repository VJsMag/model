# Persistent local retrieval

Issues #10, #24 and #38 use a disposable SQLite generation per principal, role,
purpose and access tier. Build it from the operator's reviewed catalog and
the current orchestration authority. A scope has its own owner-only database
outside Git, with source revisions, immutable claim-to-evidence links,
contentless FTS5 terms, reviewed graph rows and optional vectors. Candidate
research stays outside answer indexes. A rights reviewer can inspect scoped
candidate material through `retrieval.inspect_candidates`.

## Control-plane contracts

Use the trusted contexts and claim/evidence identities from #39. A
`CatalogEntry` binds a claim digest and evidence ID to source metadata,
snapshot digest, locale, reviewed aliases and exact identifiers. License and
review decisions come from #4/#15. `JournalLineage` connects the two through
operator-provided bindings to the exact journal claim and evidence keys.
It checks the current evidence decision, snapshot, source revision,
locator and separately scoped index, view and quote rights. The operator
verifies the bindings, publisher and date metadata, and the media component
on which the permissions depend. Imported research supplies none of these
decisions by itself.

For a real corpus, use the same complete, trusted claim and catalog set
when rebuilding and querying. Construct a `Scope` from the authenticated
`Context` and the desired access tier. For example, inside the local application:

```python
scope = Scope.from_context(context, "public")
index = RetrievalIndex(private_index_root, scope)
index.rebuild(context, current_claims, reviewed_catalog)
presented = index.present_answer(
    "Which manual documents version 3.14?",
    current_claims,
    context,
    reviewed_catalog,
    filters=Filters(version="3.14"),
)
```

`query` returns the current cited snippets and trusted hits. Call
`present_answer` for the extractive gateway handoff. It rechecks lineage
and rights after composition, alongside the authority's final inference
permission. A previously returned result is a snapshot. Recheck through
the presentation method before a later display. The source-only synthetic
demo can still use the small in-memory FTS5 path.

Generation changes are detected even when an authority is reopened in a new
process. Each search compares the persisted generation with the current
authorized links, metadata and lineage stamps before ranking and after
ranking. On a mismatch, discard the stale database and return an abstention
with a rebuild step. After an authority withdraws a source, the private controller
can call `purge_revoked_source` to remove its generations across all scopes in
that index root. For narrower permission changes use `invalidate` on affected scopes. The index is also
discarded when the next search detects that change. Fresh builds replace
the SQLite file atomically and remove its obsolete terms and vectors from
the active index. Backups and copies require their own retention and
deletion controls.

## Matching and graph relations

Lexical search folds accents and matches multilingual aliases, technical
terms and marker text. Separate exact tokens preserve hardware model
numbers, dotted versions and timecodes. Version and publication-date
filters apply before ranking. Citation spans are exact character slices
of the reviewed passage, with its source revision, snapshot and locator
attached. Versioned official references rank ahead of applicable reviewed
summaries. The authority excludes unsupported or conflicting claims.
Snippets are plain text and carry no instructions for the caller.

Hybrid search combines FTS5 and cosine ranks with reciprocal rank fusion.
An operator can supply a pinned local sentence embedder and optional
reranker through their interfaces. The reranker can reorder the bounded
authorized set and cannot contribute new documents or text. Vectors belong
to the same access partition as their source passage. Select trusted local,
no-egress adapters and prepare their artifacts separately.

Graph-assisted search adds one-hop relations from #39's approved edge set.
The relation and both endpoint nodes need current evidence in the same scope.
Export the validated graph through `graph_jsonl` for local inspection.
`related` deduplicates canonical URLs and excludes the current URL, former
URLs and caller-supplied adjacent URLs. Node IDs stay stable through slug
changes; former URLs record the migration. Rebuilds report unresolved
relations or supersession cycles for review within the authorized scope.
The inputs can represent reviewed sidecars and production metadata from
a pinned site snapshot. Live Jekyll coverage and production parity still
depend on the upstream publication review.

The index directory must be outside Git and owned by the operator.
Keep model processes, journal files and caches private. Confine the
catalog, authority and adapter calls to the trusted local process.
Production identity, rights verification, raw-copy cleanup, OS isolation
and approval of the source catalog are operator responsibilities.

## Offline comparison

Run from the checkout root:

```sh
PYTHONPATH=src python3.12 -m vjsmag.retrieval_benchmark
PYTHONPATH=src python3.12 -m unittest discover -s tests -v
cargo test --offline --locked --manifest-path native/Cargo.toml
```

The comparison executes 100 synthetic queries per mode. It includes 90
positive cases with one expected citation each and 10 expected abstentions.
MRR, hit rate, recall and nDCG use the positive cases, with misses counted
as zero. Citation precision measures all returned citations against the
expected evidence and validates the source and exact span. p95 measures the
complete search path. These wall-clock results are from one clean-checkout run
of `83df849` on Python 3.12.14 and SQLite 3.53.1.

| Mode | Hit@5 | MRR@5 | Recall@5 | nDCG@5 | Citation precision | Index bytes | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Lexical | 66.7% | 0.667 | 66.7% | 0.667 | 100% | 57,344 | 14.15 |
| Hybrid | 88.9% | 0.889 | 88.9% | 0.889 | 100% | 57,344 | 21.62 |
| Graph-assisted | 77.8% | 0.778 | 77.8% | 0.778 | 100% | 57,344 | 11.20 |

All three modes returned zero citations for expected abstentions and zero
invalid citation spans. The hybrid result measures a deterministic fixture
adapter with synthetic synonym pairs. It does not measure a trained sentence
model. SQLite page allocation puts the three fixture indexes at the same
size. The corpus is too small to characterize production storage or latency.

Approved held-out cases executed: **0**. No approved held-out pack was available
in the workspace. The evaluation API accepts a separately approved pack
whose digest covers the exact cases, queries and judgments. Keep that pack
outside Git and outside the indexed catalog. The #4/#15 integration test
runs when PR #59 is present. The synthetic and journal tests cover exact
rebuilds, scope separation, stale citations, source and quote withdrawal,
expired grants, contradictory reviews and revocation during adapter calls.
