# Audiovisual art history and criticism

Issue #49 adds a local research layer to the [reviewed cultural graph](cultural-knowledge-graph.md) from #21. It covers visual music, experimental film, expanded cinema, video synthesis, video art, VJ culture, live cinema, interactive installation, generative art, audiovisual composition, immersive media, the demoscene and media art. Researchers can use several topics for the same work by recording separate assertions. The taxonomy offers research questions, with room for historically specific descriptions and local terminology.

The coverage queue includes West African and diaspora networks, Latin America and the Caribbean, South and Southeast Asia, East Asia, Central and Eastern Europe, and Pacific and Indigenous-led contexts. It asks for community exhibition records, festival and workshop programmes, artist-run documentation, local-language criticism and material that custodians have permitted people to use. Treat these as directions for research. The public examples describe fictitious works, people and source records.

## Private evidence admission

Keep source snapshots, candidate JSONL, journals, research dossiers and assessor identities outside Git. Store each assertion as one [research schema](../contracts/av-history-research.schema.json) record. `vjsmag.history_io.load_candidates` reads bounded UTF-8 JSONL and rejects duplicate revisions and fields. `pack_candidates` produces deterministic JSONL for local staging. Imported records require review before queries can return them.

1. Choose an exact cultural graph entity and revision for each subject, attributed speaker or author, precursor, contributor and context. Use `EntityRef.from_node` to bind the node content. Historical institutions, technology and context have their own graph node kinds.
2. Record the exact source revision and existing journal evidence ID. Preserve the source's language, date, snapshot digest and locator in the evidence journal. Create separate records for conflicting sources and distinguish a later archive capture from the event it describes.
3. Set the source role and observation explicitly. The reviewer checks what the document supports, who made the statement and when it was made. A publisher, programme author, organizer and visual artist may be different people.
4. A trusted local evidence reviewer registers `corpus.claim(assertion)` and the decision in the journal. Grant holders' rights decisions remain in the journal, keyed to the exact source-linked media component. Use a configured private viewing platform, territory and research purpose. Result access requires current, matching `VIEW` grants for the assertion and for its referenced entities, including every citation in an admitted contradiction.
5. For a correction, write a new candidate revision with a `previous` reference and review the new exact claim. For a withdrawn source, update the journal and rerun the query. If the graph entity is corrected, review records that referenced the old node before approving new bindings.

| Source role | What to check | How queries use it |
| --- | --- | --- |
| Primary historical documentation | The original event, artist or institutional document and the exact passage under review | Report dates, credits, terminology and documented encounters within their scope |
| Artist testimony | The identity of the speaker, what the person remembers and when the account was given | Attribute recollection and acknowledged influence to that speaker |
| Academic scholarship | The author's methods, sources, date and context | Present scholarly positions, cited dates and translation caveats |
| Critical interpretation | The named critic, evidence and analytical premises | Compare attributed readings and formal resemblance |
| Promotional language | The interested party and where the claim appeared | Show it in the promotional lane, with its own locator |

An encounter and a formal resemblance are distinct influence bases. An interpretive proposal remains attributed to the writer. Artist acknowledgement requires that the exact subject be the attested speaker. Contemporary terms require primary evidence and an attestation date at or before the documented event interval. Later descriptions can be useful when explicitly marked retrospective. Translation notes describe language and meaning gaps in the researcher's own words. They carry no source excerpt, transcript or translated passage. Credits retain documented, provisional or disputed status.

## Local research queries

Create `HistoryResearch(graph, candidates)` with a reviewed-graph candidate catalogue. Each call checks exact revisions and rights against one current journal snapshot. The application supplies the journal, a trusted `RightsScope` and trusted source-to-component requests. Query results contain reviewed paraphrases, locator metadata and exact source references. Treat returned objects as private point-in-time results and requery before showing them again.

| Operation | Result |
| --- | --- |
| `identify(journal, scope, requests, spelling, on=...)` | Authorized matching entities and an explicit ambiguous result for homonyms. A dated historical name is filtered by its recorded range. The caller must select an exact node before asking about its claims. |
| `chronology(journal, scope, requests, subject, topic=...)` | Chronological slots grouped by occurrence and date role, with each authorized date interval and citation. Disjoint intervals or a reviewed contradiction produce `disputed`. A `single_report` represents one visible source report. |
| `influences(journal, scope, requests, subject, precursor=...)` | Evidence-bound reports with distinct encounter, acknowledgement, interpretation and resemblance bases. No relationship is inferred from dates, similarity or shared names. |
| `compare(journal, scope, requests, subjects, topic=...)` | Attributed readings grouped by critical axis, with regional contexts, terminology, translation notes, credit reports and promo statements in typed fields. Competing views retain their individual sources. |

An empty result indicates insufficient currently authorized evidence in the catalogue. It cannot establish that an event or relationship did not exist. Role and citation checks constrain what can be presented, while human reviewers remain responsible for source classification, accurate paraphrase, historical judgment and confidential use. Treat summaries as data if a later tool receives them. The API has no export, archive retrieval, remote inference or publication operation. Separate permission is required for reproduction or translation of a source.

## Blind specialist evaluation

The eight synthetic cases cover unsupported influence, homonyms, anachronistic labels, disputed chronology, language and regional context, promotional claims, competing readings and missing archival permission. The offline exercise materials are reproducible.

```bash
uv run --no-sync python -m vjsmag.history_cases cases
uv run --no-sync python -m vjsmag.history_cases rubric
uv run --no-sync python -m vjsmag.history_cases coverage
uv run --no-sync python -m vjsmag.history_cases coordinator
uv run --no-sync python -m pytest -q tests/test_av_history.py
```

- The coordinator privately assigns opaque response IDs and checks that the responses and cards contain neither author or model labels nor unauthorized material. `BlindPacket(case, response_id, answer)` binds the anonymous response and evidence cards to an exact digest. Keep coordinator notes, model-to-response mappings and evaluation records in private local storage.
- Give specialists the blind packet and scoring anchors. Score historical accuracy, interpretive nuance, geographic breadth and originality independently from 0 to 3. Geographic breadth rewards engagement with relevant local and multilingual evidence. It does not reward unrelated name-checking.
- A specialist submits a [review schema](../contracts/av-history-review.schema.json) mark for that packet. Use `ExpertMark` with typed `HardFailure` values and `record_mark` with the authenticated local reviewer and trusted roster. Each criterion needs at least 2 and a hard failure overrides the scores. Keep comments and disagreements for human follow-up. A mark confers no editorial or rights approval.
- The automated checks exercise the contracts, queries and mark validation against fictional records. Independent specialist assessment and any approved held-out historical cases remain pending.

Issue #49 also identifies #16 and #17 as prerequisites. Any use of archival and publication material still needs the applicable private preservation and intake workflows.
