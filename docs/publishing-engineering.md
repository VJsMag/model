# Publishing engineering

The source audit for model issues #8, #14, #26 and #27 is pinned to website commit `6f548763c38478a1189e5ce993ff7997900df3d8`. Keep the website clone, generated pages, reports and repair journal outside the model checkout. The audit reads the local Git object database. It records binary asset paths and object IDs without opening them, and executes no website code. [Pinned website tree](https://github.com/VJsMag/website/tree/6f548763c38478a1189e5ce993ff7997900df3d8)

## Source findings

| Subject | Findings at the pinned commit | Source |
| --- | --- | --- |
| Story list and search | `js/vjs.js` binds to `data-story-list`. Its `wordMatcher` matches title, description, tags and type label from `stories.json`. It lowercases tokens and uses Unicode word boundaries. The separate `search.json` contains a wider set of fields. A term outside the matcher's fields, or an accent variant such as Sonar for Sónar, can miss this match path. | [Matcher](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/js/vjs.js#L136-L144) · [Binding](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/js/vjs.js#L337-L348) · [Story list](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/_includes/vj/story-list.html#L16-L24) · [Legacy index](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/search.json#L5-L23) |
| NDI slate | The NDI post supplies a local poster and a VJs TV destination. The post includes the inline box, and the post layout includes the desktop box. The asset include binds both to `page.asset`, uses distinct anchor IDs and applies the HTML `download` attribute only to local files. A missing native player is consistent with the accepted media migration. The audit did not contact the VJs TV destination. | [Post asset metadata](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/_posts/2026-12-05-bring-a-guest-vj-into-resolume-over-ndi.md#L10-L14) · [Inline and desktop asset](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/_includes/vj/asset.html#L6-L22) · [Desktop layout](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/_layouts/post.html#L121-L125) · [Media migration PR](https://github.com/VJsMag/website/pull/30) |
| MUTEK chronology | The event range is 20–25 August 2024. The post date is 25 August 2024 and the written date is 5 December 2026. The layout labels event and written dates separately. The Latest index offers written and historical sorting, and RSS items use `post.date`. | [Post front matter](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/_posts/2024-08-25-when-the-screen-left-the-wall-at-mutek-montreal-2024.md#L5-L7) · [Layout](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/_layouts/post.html#L62-L72) · [Latest](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/latest/index.html#L7-L11) · [RSS](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/feed.xml#L14-L20) |
| Design and contributor navigation | The merged redesign is the baseline. Write has a publishing-reference link and a separate pitch link. The stylesheet imports Sass partials. The head template gives the stylesheet a build-time query parameter. A stylesheet caching diagnosis still needs response headers and a browser test at the affected revision. | [Redesign PR](https://github.com/VJsMag/website/pull/29) · [Write](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/_pages/write.html#L7-L13) · [Sass entry point](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/assets/css/magazine.scss#L8-L11) · [Stylesheet link](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/_includes/head.html#L27-L30) |
| Build and deployment | The local Replit command serves a Jekyll preview. Deployment configuration separately names the Jekyll build command and `_site` output. The lockfile records Jekyll 4.4.1, the Linux x86-64 platform and Bundler 2.4.10. The tracked tree has no `.github/workflows` entries. These findings describe configuration at the pinned source. Active deployment and platform-specific build results are unverified. | [Local run](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/.replit#L20-L28) · [Deployment configuration](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/.replit#L36-L39) · [Jekyll version](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/Gemfile.lock#L23) · [Platform and Bundler](https://github.com/VJsMag/website/blob/6f548763c38478a1189e5ce993ff7997900df3d8/Gemfile.lock#L78-L88) |

Website issues #13 and #14 are historical UX and design context. The source confirms the NDI download change, separate event and written labels, the implemented Events filter and order controls, and the publishing-reference route. Reader comprehension, poster legibility, real article overflow and repeated related destinations across the website remain unmeasured. Use dates and counts in the historical issues only with the original audit. [Website #13](https://github.com/VJsMag/website/issues/13) · [Website #14](https://github.com/VJsMag/website/issues/14)

## Reproduce the pinned audit

Use the model's locked Python 3.12 environment. Supply a separate, reviewed local website clone containing complete objects for the selected commit. Full commit SHAs are required. No worktree is needed.

```sh
sha=6f548763c38478a1189e5ce993ff7997900df3d8
out=$(mktemp -d)
website=/path/to/read-only-website-clone

python -m vjsmag.publishing preflight "$website" --sha "$sha"
python -m vjsmag.publishing audit "$website" --sha "$sha" > "$out/graph.json"
python -m vjsmag.publishing audit "$website" --sha "$sha" --trace js/vjs.js > "$out/search-trace.json"
python -m vjsmag.publishing audit "$website" --sha "$sha" \
  --trace _includes/vj/asset.html --reverse > "$out/asset-impact.json"
```

Each graph file has a Git blob ID. Each reference has a source line and a literal, symbol or classified value. Follow `source` to `target` for dependencies, and use `--reverse` for affected outputs. For example, the NDI post depends on both its poster path and the asset include. The include records its `page.asset` and poster bindings. To compare commits, supply `--previous` with a second full SHA already present in the clone. The tool reuses unchanged blob analysis, recalculates edges and detects exact-content renames. A rename that also edits the file appears as a removal and an addition.

The pinned run recorded **656 tracked file records, 2,152 edges and 48 dynamic-reference notes**. File records include asset metadata and represent neither the rendered inventory nor article counts. Literal tracing handles common Jekyll conventions. Dynamic Liquid, collection routes, filters, YAML constructs and output eligibility may require comparison against generated HTML. Missing literal dependencies are reported separately from dynamic references. Tracked build output, drafts, vendor trees, common secret files and symlinks are excluded from text reads.

## Validate a local preview

```sh
python -m vjsmag.publishing fixture "$out/clean"
python -m vjsmag.publishing fixture "$out/bad" --bad
python -m vjsmag.publishing validate "$out/clean/site" "$out/clean/manifest.json"
python -m vjsmag.publishing validate "$out/bad/site" "$out/bad/manifest.json"
python -m vjsmag.publishing diff "$out/bad" "$out/clean" --output "$out/comparison.html"
node tools/check_publishing_browser.mjs "$out/clean"
```

The deliberately bad validation exits 1. Exit 0 means no blocking findings. Exit 2 indicates invalid input or an unavailable input environment. The HTML comparison escapes finding text and contains no live resources. In the synthetic run all six clean pages passed. The damaged fixture produced 14 errors and one warning across metadata, rights-review expiry, broken anchors, missing media, duplicate stories, indexed URLs and stale technical references.

The manifest names the pinned source for each route, authors, review date, publication status, historical and written dates, and any reviewed access failures. Page records also accept `media_rights` and `media_review_until`. Enter these fields from separate human review. Expired and denied flags produce findings. A missing flag is reported as unknown when media is present. The validator reads artifact metadata and reports generated-page, internal-link, anchor, header, artwork, WebP width, canonical, Open Graph, sitemap, RSS and search-index defects. External URLs are never requested. Observed access failures can be supplied by a reviewer. Unobserved external media is reported as unverified. Include every canonical page in the manifest for a complete rendered audit, and pass `--repo "$website"` to verify its source references.

For a real baseline, a reviewer needs a disposable x86-64 Linux runner with an approved Ruby and a cached bundle matching `Gemfile.lock`. Review the pinned Gemfile, plugins, and inputs before staging a fresh source copy. Run unprivileged with networking disabled, no credentials or deployment hooks, frozen dependencies, and a fresh destination outside the source.

```sh
BUNDLE_FROZEN=true JEKYLL_ENV=production bundle exec jekyll build \
  --source "$reviewed_source" --destination "$out/generated"
python -m vjsmag.publishing validate "$out/generated" "$reviewed_manifest" --repo "$website"
```

The Cloud preflight found no Ruby or Bundler and no cached Jekyll image. The real Jekyll baseline build and full rendered article inventory were therefore unmeasured. The source graph and synthetic preview results are reproducible without those tools.

## Reader journeys

Chromium 156 exercised each synthetic journey at 320, 390, 768 and 1440 pixels with page scripts enabled and disabled. Browser requests were limited to allowlisted fixture routes and assets. The harness tested heading count, horizontal overflow, keyboard focus with a skip link, jump targets, reduced motion, link purpose, restoration of the Events filter and focus on return to its story link. The Events journey supports the same `type=event` parameter as the pinned story list. The local browser fixture substitutes a text slate for the external production video. Form submission is blocked.

| Synthetic journey | Observed result |
| --- | --- |
| Home → NDI → line-check slate | Three actions through the article, in-page jump and local fallback. Chromium read the expected fictional slate in all eight viewport and script combinations. |
| Events → MUTEK → Written | Two actions from the filtered list. The page exposed separate event and written dates and restored the filtered history entry and story-link focus. |
| Write → Publishing reference | One action from Write. The destination retained the RSS link. |

Use `CHROMIUM_BIN` to select an installed Chromium binary. Run the harness with its default Chromium sandbox. The optional `--nested-sandbox` flag is for trusted synthetic fixtures inside an already isolated runner where Chromium's own sandbox is unavailable. The measurements cover emulated browser geometry and navigation. The audit has no human readability or comprehension measurements.

## Record and retrieve repair history

Keep the SQLite journal in an owner-only directory outside any Git checkout. An observation can have several proposals. A test is bound to a proposal, and a supersession refers to an obsolete proposal or test. An idempotent retry preserves the original record. Store one JSON object per import with `id`, `kind`, `sha`, `environment`, `signature`, `paths`, and `summary`. Relevant optional fields are `parent`, `evidence`, `command`, `outcome`, `resulting_sha`, `reviewed_pr`, and `rollback`. Import operator-reviewed summaries and public GitHub permalinks. Keep raw logs, secrets and private identifiers out.

```sh
journal="$out/repair-journal"
python -m vjsmag.publishing repair "$journal" add "$out/reviewed-observation.json"
python -m vjsmag.publishing repair "$journal" list
python -m vjsmag.publishing repair "$journal" similar \
  --sha "$sha" --environment linux-x86_64-bundler-2.4.10 \
  --signature 'dependency build failed' --path Gemfile.lock
```

The redesign, media migration and stylesheet anchors above provide three starting points for local observations. For absent native video, record the intentional VJs TV migration. For a build failure on another platform, record the lockfile as a hypothesis and compare `bundle platform` and `BUNDLE_FROZEN=true bundle check` with the pinned Linux environment. Leave results `unknown` when check evidence is unavailable. To record a pass or failure, include the reproducible command, resulting SHA and evidence. Similarity uses common paths, signature words, revision and environment. The result names differences and demotes superseded findings. Results are historical outside their tested revision and environment.

The synthetic test suite checks known and unseen signatures, missing evidence, environment changes and superseded fixes. Diagnosis accuracy and proposal acceptance rates require an independently reviewed corpus and remain unmeasured.
