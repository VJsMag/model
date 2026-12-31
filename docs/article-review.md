# Private article production and correction review

The article desk builds on the [commissioning desk](editorial-desk.md), [fact checker](technical-fact-checking.md) and [evidence and rights journal](evidence-rights-journal.md). It covers #18 and the article review and correction work in #51 and #55. The operator supplies candidate writing and reviewed source annotations. The private journal records human decisions. Fixture commands use fictional articles and sources.

## Workflows

| Article | Outline and specialist review |
| --- | --- |
| Technical guide | Scope, procedure and verification. Check exact versions, prerequisites, observable results and recovery conditions. |
| Reported profile | Context, work and sourcing. Check the person's role and credits, and preserve local context. |
| Artist interview | Context, testimony and attribution. Include an exact sourced quotation with its speaker and original wording. |
| Festival review | Edition, observations and assessment. Separate the programme, recorded performances and critical response. |
| Audiovisual criticism | Work, reading and alternatives. Ground the reading and preserve competing interpretations. |
| Product analysis | Test setup, results and disclosures. Separate vendor statements, test conditions, findings and commercial involvement. |

An outline can include additional sections. Every passage appears at one outline anchor and points to reviewed evidence annotations. A draft also carries disclosure, suggested search title and description, image requirements, and unresolved editorial decisions. SEO fields are suggestions in the local preview. The [article draft schema](../contracts/article-review.schema.json) references the bundled [fact-check schema](../contracts/fact-check.schema.json) for assertions and annotations. Load submissions with `vjsmag.article_io.load_package`.

## Review a draft

1. Open a pitch and begin research. Keep documents, source captures, private notes and draft packages outside Git. The local host supplies the authenticated operator, roles and display names to `ArticleDesk`. A submitted package cannot specify a byline. An authenticated author confirms their own enrolled name on the exact revision.
2. Submit the first draft. Attach factual spans and source annotations for each passage. Store direct testimony in a separate quotation passage, with the exact speaker and turn. Use reviewed names from the local source registry. If a candidate paraphrases a source too closely, the originality check flags repeated wording for human review. Reviewers still compare meaning and context, since phrase overlap alone cannot establish whether a paraphrase is misleading.
3. For translation, retain the original quotation and exact source locale alongside the reviewed rendition and its translator. Declare protected spellings and artistic terms. Locked names and terms retain their original spelling and diacritics. An explicitly reviewed terminology mapping can supply a different rendering for a term. The markup keeps the original and translation distinguishable. Use image caption passages for source-backed captions with a separately verified credit, alternative text and exact asset revision.
4. Start review. Fact, rights, copy and workflow specialist decisions are recorded per passage. Translated passages also require translation review. The editor resolves open decisions and records the final decision for the exact revision. Current evidence, grants, the required passage reviews and an authenticated author byline determine eligibility.
5. Call `status` for holds and pending reviews, or `preview` for the marked plain-text package. The preview checks authority and permissions again at render time. When evidence or permissions no longer cover a passage, it withholds the affected wording, quotations or image caption as appropriate. For assets, it presents caption and alternative-text requirements as text. It never outputs an image or a Jekyll post.

The host creates a trusted `ReviewAccess` for a private destination and the exact article ID. Supply component-linked view, quote, translation and image reproduction requests as applicable, along with reviewed display names for speakers and image creators. The journal evaluates each exact scope and grant. The workflow compares the current evidence and rights under the same journal transaction used for each human state change. Approval includes the exact draft, review decisions and evidence basis. Retractions, revised evidence, changed grants and a new article revision invalidate the previous approval.

```python
from vjsmag.article_io import load_package
from vjsmag.article_review import ArticleDesk

desk = ArticleDesk(journal, trusted_local_operators)
package = load_package(private_package_path)
revision_digest = desk.submit_draft(package, actor=authenticated_author)
desk.begin_review(package.article, revision_digest, actor=authenticated_author)
print(desk.preview(package.article, review_access, actor=authenticated_reviewer))
```

This example starts after the host has recorded the pitch and research handoff. Use `record_review` for a passage decision, `confirm_byline` for the authenticated author's confirmation, `resolve_decision` for an editor's open decision, and `approve` for the editor's decision on the private draft.

## Record corrections and recover prior wording

Propose a correction against the current draft digest with a reason and a distinct revision. Review the passage and metadata diffs, then accept or reject the suggestion. The append-only record stores both actor identities, the reason, times, prior and proposed revisions, and affected passages. A rejection leaves the current draft and its approvals in place. Accepting a correction creates a new revision with fresh reviews. A suggestion based on an older draft cannot overwrite a newer accepted revision.

Use `corrections` for the decision history, `correction_diff` for the checked text diff, and `preview(..., revision_digest=...)` for a marked historical copy. Historical text is subject to current source rights. A rollback copies the selected earlier package into a new revision and starts review again. It cannot revive a permission, restore an old approval or make a previous source current. This correction history supports local editorial feedback and replay. It contains no training path or retrieval-ranking updates.

## Reproduce the synthetic workflow

```bash
uv run --no-sync python -m vjsmag.article_fixtures workflows
uv run --no-sync python -m vjsmag.article_fixtures corrections
uv run --no-sync python -m pytest -q tests/test_article_review.py
```

The workflows command prints six fictional, marked previews. The correction replay demonstrates rejection, a reviewed correction, approval invalidation, rollback and source retraction. The tests cover misleading paraphrases, copied wording, invented testimony, diacritic loss, unsupported captions, expired review state, direct byline injection and concurrent correction proposals. Independent blind comparison of voice and review time, and validation on approved private drafts, remain pending.
