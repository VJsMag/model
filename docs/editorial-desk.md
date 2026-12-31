# Editorial research and commissioning

The editorial desk supports proposals for VJ artists, technical breakthroughs, festivals, software releases, creative coding movements, audiovisual exhibitions and research. It covers #16, #29 and the research portion of #51. It uses local files, immutable evidence revisions and authenticated local reviewers. Keep private captures, proposed calendars, journal records and reviewer identities outside Git and CI. The public examples are fictional.

## Review a source before monitoring it

Use `SourceRule` to record an exact HTTPS URL, publisher, source role, independence group, access terms, approval dates and known interests. Have an editor verify the domain, authority, permissions, and any relationship between an original and its copies or translations. The allowlist covers primary manuals, release notes, festival programmes, artist sites, museum catalogues, research and tests, plus discovery sources such as feeds, criticism and press material. An approved discovery source can still lack authority for a factual premise.

Supply metadata from snapshots you are already entitled to use. Each available `Capture` has the observed UTC time, revision, SHA-256 digest of the snapshot, source publication date where known, locale, and normalized observations from that document. Record the original source for a supplied translation or syndicated copy. Keep the original phrasing and alternative translations in the private evidence record when they matter. The desk carries provenance and research questions forward. It has no fetching or translation component.

Use an explicit withdrawal for a confirmed removal. Rate limits, unavailable responses and omitted inputs do not erase the last available revision. Existing retained evidence stays private. A replay excludes entries that fall outside the current allowlist or approved access dates. Maintain the original authorized files separately when historical replay is required.

## Replay changes by hand

Use the [editorial desk schema](../contracts/editorial-desk.schema.json) to prepare version-1 JSON files. The inputs have a `sources`, `captures`, or optional `guides` array. Use the same command with `--previous` pointing to an earlier private report to run an incremental diff.

```bash
uv run --no-sync python -m vjsmag.desk_io \
  --allowlist /path/to/private/allowlist.json \
  --input /path/to/private/captures.json \
  --previous /path/to/private/preceding-report.json \
  --guides /path/to/private/guide-pins.json \
  --as-of 2026-08-03T00:00:00+00:00 > /path/to/private/new-report.json
```

Omit `--previous` for the first run. The report retains permitted snapshot history and recorded revisions, current snapshots, source changes and the deduplicated lead queue. Match monitored items to a stable topic and subject ID, then record an exact festival or exhibition edition and software edition and version where required. Keep different festival editions separate even when they share a name or venue. The replay retains former dates of the same edition on reschedule. Release revisions flag guide pins tied to the exact product, edition and version for human review.

The queue groups changes for a target and preserves its sources and potential conflicts. Exact duplicate digests and declared origins group copies. A newly supplied copy or translation of a story already observed can remain in the audit history without generating another proposal. Simultaneous reports about different dates stay visible as a disagreement. A monitor alert is a lead. Its urgency follows the type of change, such as a correction or a withdrawal. The workflow has no scheduler or outbound actions.

## Commission a piece for review

1. Draft a `Proposal` with a stable target, a format, an audience, regional planning context, skill and optional proposed review date. The six formats provide distinct research angles, questions and contributor role suggestions for interviews, technical investigations, equipment reviews, cultural criticism, tutorials and festival retrospectives.
2. Add exact candidate `Premise` records. A trusted local operator registers the expected `premise.claim()` in the evidence journal and records the reviewed finding and exact evidence locator. Bind the journal source revision to the reviewed URL, capture digest, publication date, language and the source-linked media component. After a correction, create the new claim revision with a supersedes reference and review it again.
3. Call `make_brief` with the live journal, the current observation report, the trusted allowlist and an authorized private `VIEW` scope and source requests. One journal check assesses exact premises and current grants. Dated source references, appropriate primary roles and independent corroboration govern the results. Biographies and credits require a dated primary record and dated corroboration from an independent origin. Press material and syndicated or translated copies remain useful as leads. Equipment test outcomes require appropriately reviewed independent tests. Sponsorship, equipment loans and affiliate arrangements are surfaced in the brief.
4. Review the brief with `render_brief` or read its typed fields. It contains audience, angle, creative and technical questions, supporting evidence, contrary accounts, uncertainty, missing sources and potential conflicts. A disputed or unsupported premise becomes an open question. Event date evidence grounds the dates recorded for that exact edition. An archived programme proves what it listed. A proposed interview is a reporting task. Research, technical review, criticism, interviewing, fact checking and copy review tasks use role labels for handoff.

Use `compare_coverage` with permissioned planning metadata about recent coverage. The report tracks topic, region, role, skill and repeat coverage. Unknown and disputed regional labels do not receive a geographic priority boost. Sponsorship and commercial input have no scoring weight. The reports describe coverage of the available records, with region assigned by an editor rather than inferred from the source language.

Use `review_calendar` to bind a proposed or reserve slot to the exact proposal revision and a contributor role. Use `calendar_diff` to review additions, removals and changed proposal dates. The JSON input can be loaded with `load_proposals` and `load_slots`. A slot is a reviewable planning record. A human editor decides what to do with it.

## Reproduce the synthetic evaluation

```bash
uv run --no-sync python -m vjsmag.desk_fixtures monitor
uv run --no-sync python -m vjsmag.desk_fixtures commission
uv run --no-sync python -m vjsmag.desk_fixtures calendar
uv run --no-sync python -m vjsmag.desk_fixtures blind
uv run --no-sync python -m pytest -q tests/test_editorial_desk.py
```

The seeded monitor has 16 labelled expected queue alerts over three manual batches. The fixture checks unchanged snapshots, withdrawal, translations, duplicate and syndicated releases, programme moves, rate limits and out-of-scope sources. The commissioning fixture checks 20 brief outcomes, including fabricated release announcements, unsupported biographies, historical and future editions, disputed credits and sponsored equipment tests.

The blind command emits anonymous brief packets with synthetic source cards and a rubric for evidence fidelity, independence, geographic coverage and practical value. Keep the automated expectations separate during a human review. Human review of these packets and evaluation against approved private material remain pending. Monitoring metrics apply to this labelled synthetic replay.
