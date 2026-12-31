# Public publication discovery

The standalone prototype for #25 and the discovery portion of #38 generates one local HTML file, with its approved public snapshot and index builder embedded. It uses no service at search time. It keeps publication discovery separate from the private retrieval corpus. The public dataset contains only the supplied, reviewed export. It does not import Jekyll, Drive, the evidence journal, or live pages.

## Build and search

Provide the three files defined in the [public discovery schema](../contracts/discovery-public.schema.json). The corpus contains reviewed public articles, original spellings, and public metadata. The manifest contains the approved public HTTPS origin, each exact document digest and the approved synonym file digest. Compute each SHA-256 over UTF-8 JSON with sorted object keys, compact separators and literal Unicode, as in `vjsmag.discovery.packed`. Confirm that all text and metadata are permitted for public indexing before approving those digests. The build rejects extra fields, private visibility, unsafe routes, unapproved revisions and unresolved canonical targets. It keeps one row per canonical route. This is a fixed snapshot. Rebuild when material is corrected or withdrawn and retire older exports.

```bash
fixtures=tests/fixtures/discovery
out=$(mktemp -d)
for format in html json; do
  uv run --no-sync python -m vjsmag.discovery \
    --corpus "$fixtures/corpus.json" --manifest "$fixtures/public-manifest.json" \
    --synonyms "$fixtures/synonyms.json" --format "$format" --output "$out/search.$format"
done
```

Open `search.html` in a current browser for interactive search. Use the topic filter or date sort to narrow the results. Snippets show the actual matched field and text with its original spelling. Media matches use public media titles, download labels and file types. A result links to the article. The prototype performs no media decoding.

## Ranking choices

- The metadata baseline replays `wordMatcher` at website revision `6f548763c38478a1189e5ce993ff7997900df3d8` over the synthetic title, description, tags and type label. It uses the fixture publication date for default date ordering. The website search source and template were read at that commit. The live metadata fetch returned HTTP 403 at the proxy. The numbers below are fixture replays. [Pinned website source](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/js/vjs.js)
- The fielded lexical variant uses accent folding, whole-token identifiers, inverted postings, length-normalized field weights and a phrase bonus. It searches headings, bodies, authors, artists, festivals, venues, software, codecs, versions, equipment models, protocols, media labels and related public entity names or aliases. Exact identifiers get the highest relevance tier. Dotted versions and numbered models retain their boundaries.
- The expanded lexical variant adds curated multilingual term substitutions and a bounded spelling fallback for ordinary words. It prefers literal results and performs spelling fallback only when the stronger tiers yield no matches. Numbered identifiers remain exact. Topic filters apply to all tiers. Snippets preserve the original source text and offsets. The page renders highlights as text nodes.
- Public graph relationships are included only as approved labels and aliases on articles. The prototype benchmarks lexical modes. Private graph traversal, multimodal search and semantic evaluation across the larger #38 dataset remain outside this benchmark.

## Reproduce the benchmark

```bash
node tools/benchmark_discovery.mjs "$out/search.json" "$fixtures/judgments.json" --html "$out/search.html"
node tools/benchmark_discovery.mjs "$out/search.json" "$fixtures/judgments.json" \
  --browser-harness "$out/harness.html"
node tools/check_discovery_browser.mjs "$out/search.html" "$out/harness.html"
uv run --no-sync python -m pytest -q tests/test_discovery.py
```

Node 20 or newer runs the engine harness. The optional browser check uses a local Chromium executable and a fresh profile. Set `CHROMIUM_BIN` if Chromium has a different command name. The browser test uses a DevTools pipe with local HTML. Use its `--nested-sandbox` flag when running the synthetic test in an already sandboxed environment where Chromium cannot create its own nested sandbox.

The fixture contains 26 canonical articles and 49 hand-labelled queries, including 43 answerable queries and six no-answer queries. Judgments emphasize the known regressions, exact versions and models, punctuation, accents, multilingual search, technical terms, media, filtered search and spelling errors. Hit@5 and nDCG@10 use answerable queries. Exact-match regressions count queries with an explicit expected top set. Snippet fidelity checks that the text and highlighted terms match their original field and offsets. The benchmark reports result IDs for every query.

| Mode | Hit@5 | nDCG@10 | Exact-match regressions | No-answer false hits | Snippet fidelity |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pinned metadata matcher | 0.0930 | 0.0930 | 14 | 0 | — |
| Fielded lexical | 0.7442 | 0.7354 | 0 | 0 | 1.0000 |
| Expanded lexical | 1.0000 | 0.9961 | 0 | 0 | 1.0000 |

| Query | Metadata replay | Expanded lexical |
| --- | --- | --- |
| Sonar and Sónar | Neither returns the relevant pair | Both return the same two IDs with the original spelling |
| DXV3 | No match | *Where Did the Missing Frame Go* first |
| line-check slate | No match | NDI Guest VJ Handoff first |
| NDI | Two relevant IDs | Same two |
| cue sheet | Three relevant IDs | Same three |

The packed data measured 3,916 bytes for the metadata baseline and 15,352 bytes for the lexical snapshot, or 1,332 and 3,808 bytes with gzip. Serialized postings used 18,691 bytes as a size proxy. The browser builds its live postings from the embedded snapshot. The standalone HTML measured 32,106 bytes. These measurements describe the fixture and do not estimate memory consumption or production index size.

On a cloud AMD EPYC 9V74 with Node 24, query p95 was about 0.11 ms for metadata, 0.24 ms for lexical and 0.19 ms for expanded. Chromium 156 also ran both a 1440 × 900 desktop viewport and a 390 × 844 phone viewport on the same host. In one run, desktop p95 was approximately 0.18, 0.30 and 0.70 ms. Phone-viewport p95 was approximately 0.25, 0.20 and 0.22 ms. Those are emulated viewports. The browser test checked actual form submission, the first result and its highlights, and that the page fit the viewport. The timing includes search and snippets and excludes page display, network and process launch. Cold timings include JSON decode and index construction and are reported by the harness. Small timing differences vary between runs.
