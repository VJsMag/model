# Private Drive staging and research reconciliation

The staging commands use the exact VJs Mag Drive folder selected by the private
operator. Configure `VJSMAG_DRIVE_ROOT` with that folder's ID and
`VJSMAG_DRIVE_ACCESS_TOKEN` through the local secret environment. Use a short-lived
Drive read-only OAuth token from an identity whose access is restricted to that
folder. Keep the token, root, manifest, staging directory and reports outside
Git and CI. The client makes GET requests to `www.googleapis.com` and uses the
system TLS trust and inherited HTTPS proxy settings. Redirects are rejected.

## Run the stages independently

```sh
export PYTHONPATH=src
python3.12 -m vjsmag.drive_stage --stage "$VJSMAG_STAGE" scan --dry-run
python3.12 -m vjsmag.drive_stage --stage "$VJSMAG_STAGE" scan
python3.12 -m vjsmag.drive_stage --stage "$VJSMAG_STAGE" --manifest "$VJSMAG_MANIFEST" process --limit 25
python3.12 -m vjsmag.drive_stage --stage "$VJSMAG_STAGE" --manifest "$VJSMAG_MANIFEST" report --write-private
```

Use a dedicated local directory with an existing parent. The command creates an
owner-only stage outside the checkout. Standard output contains aggregate
counts. `--write-private` writes `reconciliation.json` inside the stage with
role, wave, coverage and external-exclusion details. The private operator can
inspect file IDs and revisions for the manifest through `Staging.iter_inventory()`.
Use `Staging.iter_candidates(manifest)` to prepare review packets. It retains
the current file ID, parent, revision, title,
MIME type, modified time, digest, locator and submission provenance. Use the
local evidence and rights review workflow for any subsequent admission.

`scan` lists direct parent edges with pagination and checks the configured
root and each reached folder. Shortcuts stay metadata-only. SQLite commits
each validated page with its cursor. Rerunning resumes an interrupted listing.
Use `scan --restart` if Drive rejects a stale page token or returns inconsistent
pages. The previous complete inventory remains separate from an incomplete
scan, and candidate reads are blocked while a scan or scope check is pending.
A complete scan updates changed metadata, queues new revisions and creates
tombstones for missing files. The dry run computes a diff with an in-memory
copy of the checkpoint. Content synchronization is incremental by Drive
version. Listing the whole authorized tree avoids using the broader Drive
changes feed.

`process` requires a complete inventory and explicit operator approval for
each file revision. It checks the root, ancestor edges, download permission,
MIME type and version around each read and rechecks them before saving
candidates. It also rechecks cached approved files when processing resumes.
SHA-256 identifies the exact downloaded or exported bytes. Matching hashes
expose duplicate copies while preserving each file and row's provenance.
Losing access clears staged candidate text and records a tombstone. A new
revision requires its own staging approval. A completed report reflects the
stage's last checks. Rerun the scan and processing before relying on a stale
report.

## Private manifest

The owner-only JSON manifest has three optional arrays:

| Array | Fields |
| --- | --- |
| `approvals` | `item_id`, `revision`, `staging_proof`. The proof is an opaque reference to the operator's authorization to copy for private staging. It applies to one exact revision. |
| `expected` | `item_id` (or null for a missing slot), `wave`, `role`, `kind`, `origin`, and optional `declared_author`, `source_class`, `note`. Use `register` for candidate registers. Research, draft, reference, planned, published, pilot and manifest are other useful labels. |
| `external` | `wave`, `role`, `kind`, optional `reported_rows`. This is a metadata-only exception list. No Drive IDs are accepted and no external content is fetched. |

Mark coordinator transcriptions separately from researcher submissions. Keep
the declared author separate from the reporter or researcher role. Use missing
slots or notes for the P04 register and Gemini 03 quota gap. Classify study
briefs as proposed methods and the sources register as references. Per-claim
source authors and publishers belong in the human evidence review.
Register counts derive from distinct recognized record IDs in the staged
registers. Reused evidence keys and unkeyed rows are reported separately.
Declared row totals from external registers are reported separately and never
added to the in-scope distinct count. Report-level claimed totals never enter
either register count.

The original submitted fields remain private data. Every staged candidate
carries pending review, unknown rights and unexecuted tests. Text in a file
cannot set approval, evidence status, permissions, or test outcomes. Approved
staging is distinct from permission to publish, quote or train.

## Extraction and isolation

| Drive format | Private extraction |
| --- | --- |
| Google Docs | Drive text export with character offsets |
| Google Sheets | Drive XLSX export with per-sheet rows and cell values |
| CSV and TSV | Explicit delimiters, header checks and source line locators |
| Markdown, plain text, HTML | Inert text. Markdown sections have source offsets. Links and markup stay data. |
| PDF | Poppler text extraction with page locators. Image-only pages require a separate reviewed OCR workflow. |
| XLSX | Bounded OOXML strings, sheet relationships and rows. Formula cells use existing cached values when available. External relationships are excluded. |
| ZIP | Bounded manifest with member hashes for loose-file duplicate detection. No member becomes an admitted document. |
| Media and other formats | Metadata only |

Private processing requires Linux Bubblewrap with usable namespace support
and `/usr/bin/pdftotext` for PDFs. The worker has an empty environment,
no network namespace access to the host, read-only runtime mounts and a fresh
temporary directory. It receives one approved byte stream on stdin. The
worker and supervisor impose memory, CPU, wall-time and output limits.
Downloads are limited to 8 MiB, parser output to 2 MiB, expanded ZIP data
to 16 MiB, archives to 256 entries and each member to a 100:1 expansion ratio.
Tabular extraction caps rows and columns. A probe checks the sandbox before
the first private download. Processing fails closed when isolation is
unavailable.

Use an authenticated operator, owner-only storage and an appropriately
sandboxed host. Drive's separate list, metadata and byte endpoints do not
provide an atomic ancestry snapshot. Read-only credentials scoped at Drive,
revision rechecks and private storage are complementary controls. Revocation
disables active staging references. Control retention, backups and previously
copied review packets separately. A database purge does not guarantee erasure
from underlying media or backups.

## Synthetic reconciliation report

The mock fixture verifies 49 in-scope files, eight Wave 02 pilot slots and 95
distinct staged register IDs from three registers. Nine metadata-only external
entries contain 70 reported rows across three external registers. No external
rows contribute to the distinct count. The fixture also detects one ZIP
member that duplicates a staged loose file. These are synthetic acceptance
checks, with real inventory counts and primary-locator samples pending
authorized access.

| Corpus source class | Staging support | Independent review gap |
| --- | --- | --- |
| Official manuals | PDF, Markdown, Docs | Product version and first-party section |
| Standards | PDF or structured register | Edition, clause and access terms |
| Museum archives | Text and structured metadata | Authority, accession and image rights |
| Scholarly papers | PDF, bibliographic rows | Publisher, version and document license |
| Artist interviews | Docs, text or PDF | Speaker identity, transcription provenance and consent |
| Festival programmes | PDF, Docs or Sheets | Edition, credit and programme authority |

Reproduce the mock suite from the checkout root with
`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3.12 -m unittest discover -s tests -v`.
The tests use synthetic Drive responses and parser fixtures, with a separate
Poppler smoke check when the binary is present. The onboarding Cloud has no
designated root and Drive OAuth binding, and the Bubblewrap namespace probe
failed there. Real metadata, extraction and private reviewer sampling remain
unverified.
