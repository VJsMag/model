# Long-document retrieval and review context

## Stage and admit document passages

Use `vjsmag.long_documents.segment` on authorized, already-extracted text. A `Page` carries a physical page number or `None` for one unpaginated transcript. Pass `markdown=True` for ATX heading nesting, pipe tables and fenced blocks. For PDF transcripts, pass reviewed `LayoutMark(start, end, label, level)` ranges for headings and `level=None` for whole tables. Preserve page breaks and text exactly as received. Ranges are half-open Unicode code point offsets in the extracted page. They can be used to recover the exact passage from that transcript. Review OCR, visible table alignment, pagination and reading order against the original before admission.

Each segment contains its original text and a journal-compatible locator. The anchor contains the hierarchy of heading titles and stable section ordinals for that extraction, plus a paragraph or table ordinal and any operator-supplied table label. Page, range, source revision and snapshot SHA-256 travel with the citation. Tables preserve all cells, headings and units in one passage. Record an explicit reference when a footnote, a table continuation, another paragraph or a second document governs the finding. Stage a new source revision when the approved extraction changes. A passage above the journal's 8192-byte admission limit needs separately reviewed exact ranges and reference dependencies to retain the necessary context.

Segments are candidates. A reviewer enters the source revision, exact segment locator and passage as an `EvidenceRecord`, adds the applicable claim and qualifications, and establishes the evidence and rights binding through the existing journal. Staging never proves the claim or grants any rights. Keep extracted documents, layout marks, review requests and context outputs in owner-only storage outside Git. [Evidence, rights and workstation workflow](local-workstation.md)

## Request a context package

Load reviewed bindings with the workstation's existing `load` command. Write a private request with schema 1 and these fields:

| Field | Contents |
| --- | --- |
| `bindings` | Array of approved 64-character binding IDs from the workstation catalog. Include the passages for all applicable manuals or editions and their dependencies. |
| `facets` | Up to eight objects with `name`, `query`, `version` and `compare_versions`. Use a focused question such as `RIVET-08 clock 59.94` and the exact reviewed version, or `null` if no version is specified. To request an explicit comparison use `compare_versions: true` and `version: null`. |
| `references` | Array of objects with `origin` and `target` binding IDs and a `label` such as `Table 3` or `[^scope]`. Use rights-cleared passages for the labels and targets. |
| `window_bytes`, `reserve_bytes` | UTF-8 byte budget and reserved overhead. The byte limit includes queries, citations, qualification text and graph links. |

```sh
"$workstation" --root "$state" long-context \
  --request "$private/context-request.json" --output "$private/review-context.json"
```

The workstation resolves bindings in one journal snapshot and rechecks them in a fresh snapshot before writing the package. Every selected collection member must still satisfy index, view and quote scopes. A withdrawal, superseded claim, stale binding, journal contradiction or missing grant withholds the package and returns exit 4. Each request writes to a new owner-only path. Previously exported copies require the workstation's usual withdrawal procedure.

Section and passage text are indexed in local SQLite FTS5 using accent-insensitive matching. The package lists a finding per facet or known version, the exact approved statement and claim kind, its limitations, and the complete cited passages. The `finding_ids` identify direct findings. The larger `evidence_ids` list also includes required supporting material. One package can synthesize findings across several documents while keeping author statements, vendor claims and version restrictions attached to their own citations. A declared source version constrains otherwise unversioned claims and cannot silently disagree with a declared claim version. It stays a candidate for human review.

References resolve to exact authorized bindings, including cross-document references. Conventional numbered references in the supported languages and Markdown footnote markers require a declared target. Add other dependencies explicitly during review. A missing, ambiguous or incompatible version target withholds the affected context. Duplicate references and cycles share a single copy of each required passage. A facet with multiple materially different exact statements or qualifiers at the same version requires review. This conservative comparison can also flag equivalent paraphrases. Semantic contradiction detection and automatic footnote discovery across arbitrary PDF layouts require separate verification.

Context compression includes or excludes intact evidence bundles. The packer can use a smaller equivalent bundle with the same reviewed statement, claim kind, qualifications and version. If any requested facet lacks a complete fitting bundle, it abstains. The Python `assemble` API supports a local tokenizer callback with a token budget for authorized integrations. Count the actual serialized payload with its chat template and reserve the answer budget. The workstation command offers a byte-bounded human-review package. Generation and transmission are separate operations and require their own authorization.

## Reproduce the comparison

```sh
PYTHONHASHSEED=0 TZ=UTC uv run --offline --locked --no-sync \
  python -m vjsmag.long_context_benchmark
```

The suite contains 25 synthetic requests across 51 reviewed fixture records and five timing repeats. Both strategies see the same approved heading labels and passages, apply the same version and reference rules, and pack the same intact evidence units. The baseline uses 256-code-point windows on flat per-page text. The hierarchical strategy indexes headings separately from their paragraph or table text. Hit@5 and MRR use 21 positive facets. Citation precision measures relevant emitted passages, including required reference targets. Latency includes building the scoped in-memory index on each request. The run exercises the accepted journal and workstation boundaries in tests. It requires no weights or hosted provider.

See the [recorded metrics](long-context-benchmark.json) for the actual run. Hierarchical retrieval passed 25 of 25 cases and fixed windows passed 21 of 25. Two fixed-window queries missed the expected passage entirely. Two ranked it below an adjacent block and abstained under the disagreement rule. Both strategies preserved all citations they emitted. The corpus deliberately includes hierarchy-dependent questions as well as direct body matches. These results characterize the fixtures. Private held-out corpora, model accuracy and production latency remain unmeasured.
