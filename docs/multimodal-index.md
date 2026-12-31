# Local multimodal knowledge index

Use one private workstation query to find reviewed documentation, images, diagrams, audio features, video frames, captions and timecoded observations. Results are source references for editorial review. The index reads descriptions and numeric features already prepared by a cleared local workflow. It stores no media attachments, fetches no URLs and starts no inference processes.

## Review and admit sources

Keep the workstation, catalogs, derived metadata, embedding files and reports in owner-only storage outside Git. Set the workstation operator to a trusted evidence reviewer before admitting an observation. Admit the exact source SHA-256 and rights component in the decision journal first. The journal binds an approved observation to that pair and checks that the component kind fits the observation. Each revision has a stable key. Use a new `revision`, the previous revision as `supersedes` and a correction reason when fixing a label, count or locator. A changed value under a reused revision is rejected.

For a text document, create a supported claim and evidence binding through the existing [workstation binding workflow](local-workstation.md#initialize-private-state-and-load-knowledge). The searchable description is the reviewed claim statement. The citation retains its page, heading or other journal locator and the applicable product version. For media, use an operator-reviewed record such as this synthetic video-frame example.

```json
{
  "reason": null,
  "observation": {
    "key": {"namespace": "fixture", "identifier": "rehearsal-frame", "revision": "r1"},
    "source": {"namespace": "fixture", "identifier": "rehearsal", "revision": "r1"},
    "component": {"namespace": "fixture", "identifier": "footage", "revision": "r1"},
    "snapshot_sha256": "<SHA-256 of exact source revision>",
    "modality": "video_frame",
    "description": "Synthetic frame showing the routing check",
    "tags": ["NDI", "line-check slate"],
    "region": {"width": 640, "height": 360, "x0": 12, "y0": 30, "x1": 350, "y1": 230},
    "interval": {"stream": 0, "start_tick": 40, "end_tick": 41, "numerator": 1001, "denominator": 30000, "frame_ordinal": 40},
    "features": [],
    "supersedes": null
  }
}
```

Regions use half-open source-pixel bounds with a top-left origin. Intervals use an inclusive start tick and exclusive end tick in a reduced rational time base. Preserve stream index, original timestamps and frame ordinal from the reviewed local extractor. Use the actual frame duration for a variable-frame-rate source. Use `frame_ordinal: null` for intervals that do not represent a single frame.

| Modality | Input and citation |
| --- | --- |
| `document` | Existing evidence binding with its exact journal locator. |
| `image`, `diagram` | Image or diagram revision and source-pixel region. Set interval to null. |
| `video_frame` | Source-pixel region, original stream interval and frame ordinal. |
| `audio_feature` | Stream interval and optional numeric values with units, such as `{"name":"onset_strength","value":0.35,"unit":"normalized"}`. Set region to null. |
| `caption` | Rights-bound caption or transcript component and exact stream interval. Set region to null. |
| `timed_observation` | Stream interval, with an optional pixel region for a spatial observation. |

Tags can capture exact product identifiers, multilingual aliases or technical terms a reviewer confirmed. Reports from frame sampling, ASR, OCR, and visual or audio analysis supply candidate descriptions and locators for the reviewer. Importers do not receive approval authority. External links can appear in supported documentary references. The index never fetches or decodes them. The pending media and diagram pipelines can supply reviewed metadata through this contract without a dependency on their branches.

## Build and query the partition

Grant `index` and `view` for platform `multimodal-index` and the workstation's exact purpose, territory and article. A caption also requires `quote` for the text. Composite components must meet the same rights requirements as their children. Existing grants scoped to the ordinary workstation search do not carry over automatically. Scope and operator select a separate SQLite file. The journal supplies current descriptions and citations during review.

```sh
"$workstation" --root "$state" multimodal-admit --approval "$private/observation.json"
"$workstation" --root "$state" multimodal-load --catalog "$private/media-catalog.json"
"$workstation" --root "$state" multimodal-search --query-file "$private/media-query.json" \
  --output "$private/media-review.json"
"$workstation" --root "$state" multimodal-purge
```

The catalog lists exact journal binding or observation IDs. A load replaces the current partition and fails if a listed item lacks indexing or viewing rights. Use one object per ID in a JSON array, for example `[{"modality":"document","id":"<binding ID>","vector_basis":null,"vectors":[]}]`. Identical admissions at the same authorized source and locator collapse deterministically when their reviewed metadata matches. Distinct sources, locations, media components and per-operator partitions retain their own provenance. Use `--byte-budget` to set the maximum file size, from 40 KiB to 16 MiB. Each partition also caps the inventory at 1,024 entries. Atomic replacement can temporarily require space for two copies of the partition plus SQLite's build journal.

Use this query format to request an editorial mix. An empty modality list searches the whole authorized partition. The report goes to a new private file. The CLI prints counts or a generic failure status.

```json
{
  "text": "Find the DXV3 setup guide, patch diagram and a rehearsal example",
  "modalities": ["document", "diagram", "video_frame", "timed_observation"],
  "vectors": [],
  "mode": "metadata",
  "limit": 5
}
```

Each search revalidates the partition against the live journal before scoring. Withdrawn or superseded source revisions, removed reviewer authority, changed approvals, expired grants and stale vectors trigger an atomic rewrite of the active file. A trusted reviewer may withdraw an observation separately with `multimodal-withdraw --withdrawal "$private/withdrawal.json"`. The request contains the exact observation `key` and a `reason`. A fresh authorization check immediately before writing the report withholds it if the rights or revisions changed during ranking. Run `multimodal-purge` to refresh a partition without a search. Inactive partition files retain their old bytes until opened or purged under their own scope. Rebuilds can reintroduce a reference only if its current rights allow it. Prior report copies, provisioned vectors, backups and filesystem snapshots remain subject to the operator's withdrawal procedure. Database replacement is not secure erasure on a copy-on-write filesystem.

## Optional local vector and reranking adapters

Add a separate `embed` grant for every component whose representation is to be staged or used. For a selected catalog with empty `vectors`, run `multimodal-embedding-bases --selection "$private/selection.json" --output "$private/bases.json"`. This resolves the currently authorized citation and a hash of the exact reviewed payload. Set that reference's `vector_basis` to the exported `basis`. Run model inference separately in an approved offline worker with the already-cleared local input. Record the approved artifact SHA-256 as `model_sha256` for each vector. The index accepts precomputed results. The operator verifies which model produced them and that the input and model license permit the use.

A vector has `model_sha256`, `space`, `channel` and `values`. Each item supports up to three vectors with at most 1,024 finite coordinates each. The `text`, `visual` and `audio` channels allow a shared image/text representation, a separate audio/text representation, or a same-modality representation. A query vector compares only to a matching artifact, named space and dimensionality. Its `text` channel can rank other channels in a shared space. Supply text-projected queries for audio only if the approved model actually defines that joint space. A stale representation basis is rejected when loading. Revoking embedding rights purges the vectors while retaining the metadata if its own rights still apply.

`metadata` uses accent-insensitive FTS5 with extra weight on tags. `hybrid` fuses ranked lexical and compatible cosine results. `balanced` reranks fused results to surface different modalities with comparable relevance scores. Reranking can use newly supplied query vectors without sending query text, content or rights metadata out of the workstation. Results contain journal citations and reviewed descriptions. They never export vector coordinates or raw media.

## Reproduce the evaluation

```sh
PYTHONHASHSEED=0 TZ=UTC uv run --offline --locked --no-sync \
  python -m vjsmag.multimodal_benchmark
```

The benchmark generates 70 reviewed synthetic records across ten AV topics and 100 judged queries. It compares FTS5, image/text fusion, audio fusion, combined fusion and modality-balanced reranking. Ninety queries have judged positives and ten are lexical abstention cases. The benchmark scores recall@5 and nDCG@5 over positive queries. Citation precision measures relevant hits with exact citations across all emitted hits. Locator accuracy measures exact citation round-trips independently of relevance. Cross-modal coverage records whether at least three judged modalities appear when requested. Timings include journal authorization, SQLite ranking and a private report write. They vary with hardware and filesystem load. [Recorded results](multimodal-index-results.json)

The vectors are hand-authored fixtures aligned to the synthetic topics. Their gains validate integration and scoring behavior. Real image/text and audio encoders, neural reranking and independent held-out sources are **NOT EXECUTED**. These measurements do not evaluate ASR, sensory interpretation, decoder behavior or production retrieval quality. [Issue #23](https://github.com/VJsMag/model/issues/23) · [Issue #38](https://github.com/VJsMag/model/issues/38) · [Issue #50](https://github.com/VJsMag/model/issues/50)
