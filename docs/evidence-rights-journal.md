# Local evidence and rights journal

Issues #4 and #15 define the contracts exposed by `vjsmag.lineage`, `vjsmag.rights`
and `vjsmag.decision_journal`. They use Python 3.12 and SQLite from the standard
library. The caller operates the journal through an authenticated local control
channel and supplies the current roster of evidence and rights reviewers.

## Evidence and correction flow

1. Register a `SourceRevision` with a namespaced identifier, immutable revision,
   publication URL or opaque private reference, snapshot SHA-256, source kind,
   publisher, locale and known dates. Unknown dates remain null. A new source or
   claim revision names the current predecessor and a correction reason.
2. Record an `EvidenceRecord` with an exact locator. Heading and page locators
   use half-open Unicode code point offsets in the identified text. Page
   numbers start at one. Timed locators use half-open millisecond intervals
   on the named track. Pin each locator to the verified source snapshot.
3. Register a `ClaimRevision` with an atomic statement, kind, scope, and any
   product version and limitations. A human reviewer records support,
   contradiction or insufficiency against the exact claim and evidence
   revisions. Reviewer identity and UTC time are part of the journal event.
4. Use `assess_claim` to record a reproducible status and its evidence and
   review IDs. Relevant source authority orders citations. Facts need support
   from a source with authority in the claim's scope. Contradictions produce an
   explicit status even when a higher-ranked source supports the claim.
   An unverified assertion or missing usable review yields abstention.

Evidence identity includes the source namespace and revision, register file,
agent, wave, row and external key. Retrying an identical event is idempotent.
A different payload under the same key is rejected. Repeated URLs and wording
remain separate evidence whenever their provenance differs.

Use `add_claim` with `rollback_to` to restore the content of an earlier claim
as a new revision. History retains the correction and rollback, and the new
revision requires its own review. Source withdrawal tombstones the logical
source and all its revisions. `citation(evidence_id)` resolves the current
locator and source fingerprint within the private control channel.

## Rights checks

Register separate `MediaRevision` records for works, performances, recordings,
original files, art, footage, music, soundtracks, captions, transcripts,
derivatives and publications. Record creators and current holders separately.
List every constituent and derivative parent by exact revision. For example,
a clip can reference footage and a soundtrack, which can reference both a
recording and the underlying music. Each node needs its own applicable grant.

A rights reviewer records the holder's permission or denial, license, proof
reference, term and any conditions. `assess_rights` checks the same exact scope
for the root and every included component. Scope includes use, territory,
platform, purpose and optional article reference. View, index, quote, translate,
transcribe and reproduce are separate uses. Current grants are required from
every holder. An active explicit denial vetoes an allowance. Public accessibility
is metadata. Training always yields a denial.

The term starts at the stated instant and ends just before the expiry instant.
An embargo blocks the check until it ends, after which an explicit grant is
still required. An owner transfer creates a new media revision and requires
fresh grants. Missing ownership, proofs, attribution, a required alternative
description, or disclosure of synthetic origin require review. Free-text
restrictions remain review items until the reviewer can represent the terms in
the checked scope. The structured `findings` from an assessment form a private
review queue.

## Durable decisions and invalidation

Open `DecisionJournal(root, reviewers=…)` as a context manager with a dedicated
owner-only directory outside any Git checkout. On POSIX the journal creates a
missing root with mode `0700` and the database with mode `0600`. Use a trusted,
local filesystem and keep the database and SQLite sidecars private. The event
log is append-only. A paginated `history(after=sequence)` preserves original
reviewer identities, terms, correction reasons and withdrawals.

`assess_claim` and `assess_rights` return immutable decision receipts.
Register each derived draft, tutorial, quote, suggestion, transcript or index
revision using `track(artifact, (decision.id, …), reviewer=…)`, including every
upstream receipt on which it depends. Quotes, transcripts and indexes require
a corresponding quote, transcribe or translate, or index rights receipt.
If multiple checks are required, register all of their receipts.
`invalidations()` recomputes the current basis for those
decisions and returns a deterministically sorted list of artifact revisions,
receipt IDs and reason codes. Consumers use these results to withdraw cached
references and rebuild derived indexes. Renewing a grant creates a new basis;
an older receipt never silently adopts it. The journal keeps a durable UTC
high-water mark so a backward clock adjustment cannot reopen an expired term.

## Reproduce the synthetic checks

From the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3.12 -m unittest discover -s tests -v
cargo test --offline --locked --manifest-path native/Cargo.toml
```

The register regression generates 165 synthetic rows with 106 distinct raw
evidence keys and 42 reused keys. All 165 namespaced records survive intake.
Other fixtures exercise competing specifications, owner transfers, rollback
without inherited approval, receipt invalidation after restart, and competing
corrections against the same predecessor. Tests create temporary private
journals and use synthetic passages, proofs and identities.

## Security assumptions

The host authenticates the human reviewer, verifies source snapshots and
locators, validates the completeness of media component lists and checks the
license proofs. Use the same current roster in every process. Keep journal
access inside that host's private control channel. This API records and checks
provenance and rights. A rights assessment and an evidence assessment each
cover a separate decision, and editorial clearance remains a human action.
The gateway and import workers integrate through these explicit contracts.

SQLite transactions protect against partial writes and concurrent revisions.
A privileged filesystem owner can still alter the database or restore an older
backup. Independent audit, backup recovery, retention and deletion procedures
are deployment requirements. Withdrawal invalidates references while preserving
private audit data. The journal reports dependencies and leaves the removal of
copies and previously delivered artifacts to their owning systems.
