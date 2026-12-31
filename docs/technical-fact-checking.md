# Technical fact-checking and audiovisual journalism

The fact-checking workflow for #17 and #51 produces a private editorial review report. It follows the [commissioning desk](editorial-desk.md) and uses the [evidence and rights journal](evidence-rights-journal.md). A finding describes what a reviewed passage establishes for one draft assertion. The report always requires human editorial review.

## Extract and bind claims

```bash
uv run --no-sync python -m vjsmag.fact_extract /path/to/private/draft.txt --id draft-42 --revision r1
```

The offline extractor returns candidate assertions with their exact draft text, half-open Unicode character offsets, parent sentence, quotation spans, numeric literals, explicit versions and suggested fact types. It preserves punctuation inside quotations and decimal version numbers, and splits familiar compound assertions when both sides have their own predicate. It flags unfamiliar syntax for human interpretation. An editor binds each material assertion to a typed `Proposition`; shared or implicit subjects, mixed codecs and combined measurements may need separate draft spans. Candidate identifiers include the whole draft revision and its text, so edits require fresh bindings.

Store the private draft, typed bindings and proposed source annotations in the versioned [fact-check schema](../contracts/fact-check.schema.json). A trusted local operator checks each annotation against the original source revision and admits `annotation.claim()` with the exact evidence ID in the journal. Set the excerpt span relative to the journal's admitted passage. The citation retains the original source locator, snapshot digest and revision. Supply exact product, edition, build, hardware revision, platform, venue, date and test setup as applicable. Preserve the qualitative context, such as a future schedule, a quoted response, or a method described in a bench run.

Use `vjsmag.fact_io.load_input(path)` to read the packet. Its declarations do not authenticate reviewers or grant access. Pass the configured local journal, trusted private viewing scope and source-linked rights requests from the host application.

```python
from vjsmag.fact_check import render_report, review_draft
from vjsmag.fact_io import load_input

packet = load_input(private_packet_path)
report = review_draft(
    packet.draft, packet.assertions, packet.annotations,
    journal, private_view_scope, view_requests,
    quote_requests=quote_requests,
    translation_requests=translation_requests,
)
print(render_report(report))
```

Each call rechecks the exact annotations, active source revisions, evidence IDs, current reviewer roles and grants in the same journal snapshot. The checker compares the original admitted excerpt privately. To print a short original excerpt, the same source component must also have a matching `QUOTE` grant. A printed translated excerpt additionally needs a matching `TRANSLATE` grant and a reviewed rendition bound to the exact original wording, language, speaker, turn and translator. The editor sees the original and translation as separate fields when they can be shown. An output grant remains distinct from factual judgment.

## Read the report

| Finding | How to use it |
| --- | --- |
| Supported | The exact reviewed passage agrees with the typed assertion in scope. Review the surrounding draft and any flagged rights questions. |
| Contradicted | A reviewed passage disagrees within the same scope. The report cites the discrepancy for the editor to resolve. |
| Version-limited | The same technical observation is documented for another software version or hardware revision. Locate a matching reference before broadening it. |
| Interpretation | Attribute the critical reading or technical hypothesis and identify other plausible readings or tests. |
| Insufficient evidence | Check the open question. The reason may be an unbound draft span, a different edition, conflicting reviews, a missing grant or unavailable source evidence. |

The report includes the original claim, cited source passages or locators, the observed source context, discrepancies, suggested verification and unresolved questions. The system compares a publication's factual content only through reviewed annotations. A URL is a locator, and a matching URL cannot authenticate a passage. Quantities preserve the draft's units and compare exact rational values within the same dimension. For example, 60000/1001 fps differs from integer 60 fps, 0.012 s equals 12 ms, and GiB and GB have different scale factors. Measurements also require a matching method, statistic, run count and setup.

Manufacturer announcements, specifications and independent bench tests have separate bases. An announced number can be recorded as an attributed manufacturer claim. A reported artist statement stays distinct from a direct interview. A programme can establish scheduled dates for its exact edition and venue. The occurrence of a performance requires a record of what happened. Human editors review source context, localized dates, language nuance and semantic claims that deterministic comparisons cannot establish. The checker leaves draft wording and attribution decisions with the editor.

## Reproduce the synthetic evaluation

```bash
uv run --no-sync python -m vjsmag.fact_fixtures report
uv run --no-sync python -m vjsmag.fact_fixtures evaluate
uv run --no-sync python -m vjsmag.fact_fixtures blind
uv run --no-sync python -m pytest -q tests/test_fact_check.py
```

The fixtures exercise 44 audiovisual claims, including invented and altered quotes, translation reversals, conflicting source passages, software edition mismatches, false specifications, incorrect event editions, mismatched units and unverified diagnoses. The evaluator reports false support and missed corrections separately. The blind output provides anonymous editorial handouts with an evaluation rubric and keeps the machine expectations separate. Independent human review and private held-out evaluation remain pending.

The public Resolume 7.22 reference listed in #17 could not be retrieved from the workspace. The proxy returned HTTP 403. The committed release and festival-edition examples are synthetic.
