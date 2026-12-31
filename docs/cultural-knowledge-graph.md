# Cultural knowledge graph and preservation

The local graph models practitioners, pseudonyms, collectives, performances,
installations, works, festival series and editions, venues, movements,
techniques, interviews, recordings and publications. IDs are opaque and live
across revisions. Labels keep their original spelling, language and dated
aliases. Dates are inclusive bounds and may be open or approximate. A
canonical URL is descriptive metadata for a publication record.

A festival can have multiple dated editions. Each edition has its own
performances and venue records. A performance can carry several roles,
including visual artist, live visual operator, collaborator and audio.
Use a role description to retain what each participant controlled. A
publication byline is an `authored_by` link. It gives no visual credit.
A reported credit is returned separately from documented credits.
Interpretation and reported influence are labeled and carry their own citations.
Question turns stay in candidate history. Only reviewed answer summaries
appear in interview queries and index exports.

## Import and review

The [candidate schema](../contracts/culture-record.schema.json) applies to
each UTF-8 JSONL line. See the [synthetic candidate fixture](../tests/fixtures/culture/synthetic.jsonl).
Import validates limits, keys, revision chains and supported record shapes.
Both endpoints must be visible and have the expected types before an
edge can enter a reviewed view. `graph.pending_records()` reports missing
endpoints or invalid endpoint types to the local admission operator.

```python
from pathlib import Path
from vjsmag.culture_io import load_candidates, pack_candidates

graph = load_candidates(Path("tests/fixtures/culture/synthetic.jsonl"))
canonical_private_candidates = pack_candidates(graph)
```

`pack_candidates` serializes proposals and revision history for a private
round trip. A trust boundary separates this file from the decision journal.
The operator reviews the full typed record and submits `graph.claim(record)`
to the [local journal](evidence-rights-journal.md). It binds the exact record
contents, scope and predecessor to a claim revision. Journal reviews link to
located source snapshots. Editing a record changes the claim key. Changing
an existing row under the same ID and revision is rejected during incremental
updates. Corrections add a new revision with `previous` pointing to the head.

Give the application a trusted mapping from source revisions to
`RightsRequest` objects for the exact purpose, territory, destination and
use. The journal checks that the current permitted component belongs to
each citation's source. Claim resolution, citation lookup and rights
checks use the same journal snapshot. Unavailable or revoked source
evidence suppresses the claim, including any inferred identity grouping.
The release of a graph row does not grant access to evidence passages or
permission to reproduce media.

## Query and export

Use the host's current `DecisionJournal`, `RightsScope` and source mappings.
For a local research view, use `Use.VIEW`. For an index, use `Use.INDEX`
and a grant for that exact scope.

```python
from vjsmag.culture_io import export_reviewed

view = graph.view(journal, view_scope, view_requests)
editions = view.lookup("Tide Fixture Festival, Edition A")
report = view.edition("tide-edition-a")
review_queue = view.unresolved_identities
index_jsonl = export_reviewed(graph, journal, index_scope, index_requests)
```

`edition` returns the cited festival and venue links, individual nights,
performance-specific credits and separately cited reporting bylines. Use
`view.edges` for direct predicate queries, `view.interview_answers` for
reviewed answers, and `view.related_publications` for cited related URLs.
The latter removes duplicate, current and caller-supplied adjacent canonical
URLs. Cited exclusivity conflicts appear in `view.conflicts` instead of
the ordinary edge list. Use an explicit `exclusive_slot` for a single
credit assignment. Multiple simultaneous credits are supported by default.
Venue claims in distinct date ranges can coexist. Supersedes cycles are
held in the conflict view.

Identity search folds case and accents for lookup and returns matching
records with their original spellings. A shared spelling places visible
candidates in the review queue. It cannot change their IDs. A reviewed
pseudonym link preserves a distinct name node. A merge requires either an
explicit human-reviewed exact decision with a scoped source, or corroborating
reviewed sources with distinct publishers, source identities and snapshot
digests. Reviewers must check actual independence, including syndication.
A later split revises the decision. A split conflicting with a chain of
merges leaves that whole identity group unresolved. Exported canonical
IDs reflect the effective grouping, while original IDs and revision
predecessors remain available. No graph edges are copied between identities.

The [reviewed export schema](../contracts/culture-export.schema.json) covers
sources, locators, verification dates and the local index rights state.
`export_reviewed` rechecks admission and rights on every call. Process
exports as private snapshots and rebuild them after review or rights
changes. Rows with `conflict`, `reported_credit` or
`reviewed_identity_decision` states are annotated review data. Factual
retrieval should use the current reviewed edges and preserve their
attribution. Source passages, reviewer identities and proof of license
stay in the journal. No public export or site publishing is provided.

## Preserve publication history

A preservation row identifies an original, later edition, archival capture
or reconstruction. Original URL, capture date, archived locator, observed
credit, current canonical candidate, asset status and optional checksum
remain separate. Historical, written, published and capture dates never
stand in for one another. Keep a lost original row even when a reconstruction
is available. A confirmed match needs an explicit target and independently
corroborating reviewed sources.

`view.archive_leads` explains possible matches using recorded URL, credit
and historical date overlap. Repeated slugs and reused URLs leave identity
provisional. `view.missing_sources` and `view.preservation_counts` help
review known gaps. `Preservation.restore_status` compares bytes already
authorized for local inspection with the recorded digest. It reports
matching checksum, changed, missing or unknown. It never writes a file or
fetches an archive. Metadata access leaves reproduction rights unassessed.

Public fixtures are synthetic, including the MUTEK-labeled festival
scenario and the Sónar spelling variants. The alias test finds three of
three expected candidate records and verifies the intended merge with the
homonym and pseudonym left distinct. These are fixture results. No real
festival credits, legacy publications or restricted archives were audited.

```sh
PYTHONPATH=src python3.12 -m pytest -q tests/test_culture_graph.py
```
