"""Public synthetic cultural, credit, identity and preservation regression cases."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from vjsmag.culture_graph import CultureGraph
from vjsmag.culture_io import export_reviewed, pack_candidates, parse_candidates
from vjsmag.culture_types import (
    AssetStatus, Attribution, DateSpan, Identity, IdentityAction, IdentityBasis, InterviewTurn,
    MatchState, Name, NameKind, Node, NodeKind, Predicate, Preservation, PublicationForm, Relation, TurnKind,
)
from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsRequest, RightsScope, Use

NOW = datetime(2026, 8, 1, tzinfo=timezone.utc)
VIEW = RightsScope(Use.VIEW, "WORLD", "local-graph", "culture-research")
INDEX = replace(VIEW, use=Use.INDEX)
ACTOR = "fixture-editor"
OLDEST = date(2014, 6, 12)


def node(id, kind, label=None, **options):
    return Node(id=id, revision="r1", kind=kind, names=(Name(label or id, "en"),), **options)


def edge(id, subject, predicate, target, **options):
    return Relation(id=id, revision="r1", subject=subject, predicate=predicate, object=target, **options)


class CultureTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.now = NOW
        self.journal = DecisionJournal(Path(directory.name), reviewers={
            ACTOR: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS}),
        }, clock=lambda: self.now)
        self.addCleanup(self.journal.close)
        self.sources = {}

    def admit(self, graph, record, *, source="programme", publisher=None, authority=SourceKind.EVENT,
              snapshot=None, access=(VIEW, INDEX), finding=Finding.SUPPORTS, add_claim=True):
        assert record in graph.records
        key = RevisionKey("synthetic", source, "v1")
        media = RevisionKey("fixture-media", source, "v1")
        digest = sha256((snapshot or source).encode()).hexdigest()
        if source not in self.sources:
            self.sources[source] = (key, media, access)
            self.journal.add_source(SourceRevision(
                key, f"https://evidence.example.invalid/{source}", authority, publisher or source, digest, "en",
            ), reviewer=ACTOR)
            self.journal.add_media(MediaRevision(
                media, key, MediaKind.PUBLICATION, ("fixture-creator",), ("fixture-holder",), synthetic=True,
            ), reviewer=ACTOR)
            for scope in access:
                self.journal.add_grant(RightsGrant(
                    f"{source}-{scope.use}", media, "fixture-holder", scope, Consent.ALLOW,
                    NOW - timedelta(days=1), NOW + timedelta(days=30), "fixture research permission", "fixture-proof",
                ), reviewer=ACTOR)
        claim = graph.claim(record)
        passage = "Synthetic evidence at the exact fixture locator."
        evidence = EvidenceRecord(EvidenceKey(key, "fixture.jsonl", ACTOR, "fixture", 1, claim.key.id),
                                  Locator(LocatorKind.HEADING, f"{record.id}/{record.revision}", 0, len(passage)), passage)
        evidence_id = self.journal.add_evidence(evidence, reviewer=ACTOR)
        if add_claim:
            self.journal.add_claim(claim, reviewer=ACTOR, reason="Synthetic correction." if record.previous else None)
        self.journal.add_review(Review(
            f"{source}-{claim.key.id}-{finding}", claim.key, evidence_id, finding, Confidence.HIGH, "Synthetic exact review.",
        ), reviewer=ACTOR)
        return key, media

    def requests(self, scope=VIEW):
        return {key: RightsRequest(media, scope) for key, media, _ in self.sources.values()}

    def view(self, graph, scope=VIEW):
        return graph.view(self.journal, scope, self.requests(scope))

    def test_recurring_editions_nights_venues_and_distinct_authorship(self):
        historical = Name("Salle d’Écho", "fr", NameKind.HISTORICAL, DateSpan(None, date(2024, 12, 31)))
        current = Name("Écho Hall", "en", NameKind.PRIMARY, DateSpan(date(2025, 1, 1), None))
        nodes = (
            node("festival", NodeKind.FESTIVAL, "MUTEK Fixture"),
            node("edition-old", NodeKind.EDITION, "MUTEK Fixture / Edition A"),
            node("edition-new", NodeKind.EDITION, "MUTEK Fixture / Edition B"),
            Node(id="hall", revision="r1", kind=NodeKind.VENUE, names=(historical, current)),
            node("hall-b", NodeKind.VENUE, "Fixture Hall B"),
            node("night-a", NodeKind.PERFORMANCE, dates=DateSpan(date(2024, 9, 1), date(2024, 9, 1))),
            node("night-b", NodeKind.PERFORMANCE, dates=DateSpan(date(2024, 9, 2), date(2024, 9, 2))),
            node("next-night", NodeKind.PERFORMANCE, dates=DateSpan(date(2025, 9, 1), date(2025, 9, 1))),
            node("visual", NodeKind.VJ, "Ágata Fixture"), node("crew", NodeKind.COLLECTIVE, "Écho Crew"),
            node("author", NodeKind.PERSON, "Report Writer"),
            node("article", NodeKind.PUBLICATION, "Fixture coverage"),
        )
        edges = (
            edge("series-a", "edition-old", Predicate.EDITION_OF, "festival"),
            edge("series-b", "edition-new", Predicate.EDITION_OF, "festival"),
            edge("part-a", "night-a", Predicate.PART_OF, "edition-old"),
            edge("part-b", "night-b", Predicate.PART_OF, "edition-old"),
            edge("part-c", "next-night", Predicate.PART_OF, "edition-new"),
            edge("venue-old", "edition-old", Predicate.HELD_AT, "hall"),
            edge("venue-next", "edition-new", Predicate.HELD_AT, "hall-b"),
            edge("venue-a", "night-a", Predicate.HELD_AT, "hall"),
            edge("venue-b", "night-b", Predicate.HELD_AT, "hall-b"),
            edge("visual-credit", "night-a", Predicate.VISUALS_BY, "visual", language="pt", credited_as="Ágata Fixture",
                 role="controls the live compositing layer"),
            edge("collaboration", "night-a", Predicate.COLLABORATOR, "crew", role="controls projection mapping"),
            edge("publication", "article", Predicate.FEATURES, "night-a"),
            edge("byline", "article", Predicate.AUTHORED_BY, "author"),
            edge("reported-credit", "night-a", Predicate.VISUALS_BY, "author", attribution=Attribution.REPORTED),
            edge("wrong-credit", "article", Predicate.VISUALS_BY, "author"),
        )
        graph = CultureGraph((*nodes, *edges))
        for record in graph.heads:
            self.admit(graph, record)
        view = self.view(graph)
        self.assertEqual(view.lookup("mutek fixture", kind=NodeKind.FESTIVAL)[0].record.id, "festival")
        self.assertEqual(view.lookup("salle d'echo"), ())
        self.assertEqual(view.lookup("Salle d’Echo", on=date(2024, 1, 1))[0].record.id, "hall")
        self.assertEqual(view.lookup("Salle d’Echo", on=date(2025, 9, 1)), ())
        self.assertEqual(view.lookup("Echo Hall", on=date(2025, 9, 1))[0].record.names[0].spelling, "Écho Hall")
        old, new = view.edition("edition-old"), view.edition("edition-new")
        self.assertEqual([appearance.occurrence.record.id for appearance in old.appearances], ["night-a", "night-b"])
        self.assertEqual([appearance.occurrence.record.id for appearance in new.appearances], ["next-night"])
        self.assertEqual(old.appearances[1].venues[0].record.object, "hall-b")
        self.assertEqual(new.venues[0].record.object, "hall-b")
        roles = {proof.record.object: proof for proof in old.appearances[0].credits}
        self.assertEqual(set(roles), {"crew", "visual"})
        self.assertEqual([item.record.object for item in old.appearances[0].reported_credits], ["author"])
        self.assertEqual(roles["visual"].citations[0].locator.anchor, "visual-credit/r1")
        self.assertEqual(old.reporting[0].authors[0].record.object, "author")
        self.assertEqual(graph.pending_records()[0].reason, "wrong_endpoint_types")
        self.assertNotIn("wrong-credit", {proof.record.id for proof in view.relations})

    def test_homonyms_pseudonyms_and_independent_identity_corroboration(self):
        people = (node("alpha", NodeKind.VJ, "Sónar Fixture"), node("beta", NodeKind.PERSON, "Sonar Fixture"),
                  node("gamma", NodeKind.VJ, "Sonar Fixture"), node("alias", NodeKind.PSEUDONYM, "Luz Fixture"))
        stage = edge("alias-link", "alias", Predicate.PSEUDONYM_OF, "alpha")
        merge = Identity(id="alpha-gamma", revision="r1", left="alpha", right="gamma",
                         action=IdentityAction.MERGE, basis=IdentityBasis.CORROBORATED)
        graph = CultureGraph((*people, stage, merge))
        for record in (*people, stage):
            self.admit(graph, record)
        self.admit(graph, merge, source="artist", publisher="Fixture Artist", snapshot="same-copy")
        self.admit(graph, merge, source="copy", publisher="Fixture Press", snapshot="same-copy", add_claim=False)
        same_copy = self.view(graph)
        self.assertEqual(len(same_copy.lookup("sonar fixture")), 3)
        self.assertEqual(dict(same_copy.canonical_ids)["gamma"], "gamma")
        self.assertIn("independent_corroboration_required", {item.reason for item in same_copy.unresolved_identities})
        self.admit(graph, merge, source="independent", publisher="Independent Fixture", snapshot="other-copy", add_claim=False)
        self.assertEqual(dict(self.view(graph).canonical_ids)["gamma"], "alpha")
        merged = self.view(graph)
        self.assertEqual(dict(merged.canonical_ids)["beta"], "beta")
        self.assertEqual(dict(merged.canonical_ids)["alias"], "alias")
        self.assertEqual(merged.edges("alias", Predicate.PSEUDONYM_OF)[0].record.object, "alpha")
        self.assertTrue(any("beta" in (item.left, item.right) for item in merged.unresolved_identities))

    def test_reviewed_split_correction_and_transitive_conflict(self):
        people = tuple(node(label, NodeKind.PERSON) for label in ("a", "b", "c"))
        ab = Identity(id="ab", revision="r1", left="a", right="b", action=IdentityAction.MERGE, basis=IdentityBasis.HUMAN_REVIEW)
        bc = replace(ab, id="bc", left="b", right="c")
        ac = replace(ab, id="ac", left="a", right="c", action=IdentityAction.SPLIT)
        split = replace(ab, revision="r2", previous="r1", action=IdentityAction.SPLIT)
        graph = CultureGraph((*people, ab, bc, ac))
        for record in graph.heads:
            self.admit(graph, record)
        conflicted = self.view(graph)
        self.assertEqual(dict(conflicted.canonical_ids), {"a": "a", "b": "b", "c": "c"})
        self.assertEqual({item.reason for item in conflicted.unresolved_identities}, {"conflicting_identity_chain"})
        revised = graph.updated((split,))
        self.admit(revised, split)
        fixed = self.view(revised)
        self.assertEqual(dict(fixed.canonical_ids), {"a": "a", "b": "b", "c": "b"})
        self.assertEqual(next(item.record.previous for item in fixed.identity_decisions if item.record.id == "ab"), "r1")
        self.assertIn(ab, revised.records)

    def test_influence_interpretation_and_questions_cannot_become_credits_or_answers(self):
        records = (
            node("artist", NodeKind.ARTIST), node("movement", NodeKind.MOVEMENT),
            node("interview", NodeKind.INTERVIEW),
            InterviewTurn(id="question", revision="r1", interview="interview", speaker="artist", position=1,
                          kind=TurnKind.QUESTION, language="en", summary="Synthetic leading assertion in a question."),
            InterviewTurn(id="answer", revision="r1", interview="interview", speaker="artist", position=2,
                          kind=TurnKind.ANSWER, language="en", summary="The fixture artist was unsure about an influence."),
            edge("reported", "artist", Predicate.INFLUENCED_BY, "movement", attribution=Attribution.REPORTED),
            edge("interpretation", "artist", Predicate.INFLUENCED_BY, "movement", attribution=Attribution.INTERPRETATION,
                 confidence=Confidence.LOW),
        )
        graph = CultureGraph(records)
        for record in records:
            self.admit(graph, record, authority=SourceKind.INTERVIEW)
        view = self.view(graph)
        self.assertEqual([item.record.id for item in view.interview_answers("interview")], ["answer"])
        self.assertEqual({item.record.attribution for item in view.edges("artist", Predicate.INFLUENCED_BY)},
                         {Attribution.REPORTED, Attribution.INTERPRETATION})
        payload = export_reviewed(graph, self.journal, INDEX, self.requests(INDEX))
        self.assertNotIn(b"Synthetic leading assertion", payload)
        contracts = Path(__file__).parents[1] / "contracts"
        exported = json.loads((contracts / "culture-export.schema.json").read_bytes())
        candidates = json.loads((contracts / "culture-record.schema.json").read_bytes())
        registry = Registry().with_resource(candidates["$id"], Resource.from_contents(candidates))
        checker = Draft202012Validator(exported, registry=registry, format_checker=FormatChecker())
        for row in payload.splitlines():
            checker.validate(json.loads(row))

    def test_role_conflicts_corrected_credit_and_journal_contradiction(self):
        nodes = (node("show", NodeKind.PERFORMANCE), node("one", NodeKind.VJ), node("two", NodeKind.VJ))
        first = edge("primary", "show", Predicate.VISUALS_BY, "one", exclusive_slot="lead")
        second = edge("other-listing", "show", Predicate.VISUALS_BY, "two", exclusive_slot="lead")
        correction = replace(first, revision="r2", previous="r1", object="two")
        graph = CultureGraph((*nodes, first, second))
        for record in (*nodes, first):
            self.admit(graph, record)
        self.admit(graph, second, source="second-listing")
        conflict = self.view(graph)
        self.assertEqual(conflict.edges("show"), ())
        self.assertEqual({item.record.object for item in conflict.conflicts}, {"one", "two"})
        amended = graph.updated((correction,))
        self.admit(amended, correction, source="correction")
        self.assertEqual({item.record.object for item in self.view(amended).edges("show")}, {"two"})
        self.assertIn(first, amended.records)
        self.admit(amended, correction, source="denial", finding=Finding.CONTRADICTS, add_claim=False)
        revised = self.view(amended)
        denied = next(item for item in revised.conflicts if item.record.id == "primary")
        self.assertEqual(denied.contradictions[0].locator.anchor, "primary/r2")

    def test_archive_captures_original_missing_reconstruction_and_restore_hashes(self):
        pubs = tuple(node(key, NodeKind.PUBLICATION) for key in ("original", "scan-a", "scan-b", "new", "slug-reuse"))
        url = "https://old.example.invalid/fixture"
        copy = b"synthetic recovered bytes"
        original = Preservation(id="lost", revision="r1", publication="original", form=PublicationForm.ORIGINAL,
                                status=AssetStatus.MISSING, original_url=url, historical_dates=DateSpan(OLDEST, OLDEST),
                                observed_credit="Fixture group", uncertainty="Original publication date unknown.")
        first = replace(original, id="first", publication="scan-a", form=PublicationForm.CAPTURE, status=AssetStatus.AVAILABLE,
                        captured_on=date(2017, 1, 1), archived_url="https://archives.example.invalid/2017/fixture",
                        checksum=sha256(copy).hexdigest())
        second = replace(first, id="second", publication="scan-b", captured_on=date(2019, 1, 1),
                         archived_url="https://archives.example.invalid/2019/fixture", checksum=None)
        reconstruction = replace(original, id="reconstruction", publication="new", related_publication="original",
                                 form=PublicationForm.RECONSTRUCTION, status=AssetStatus.AVAILABLE, match=MatchState.PROVISIONAL,
                                 written_on=date(2025, 12, 9), published_on=date(2026, 1, 3))
        unused_slug = replace(original, id="slug", publication="slug-reuse", form=PublicationForm.EDITION,
                              match=MatchState.REJECTED, historical_dates=None, observed_credit=None)
        graph = CultureGraph((*pubs, original, first, second, reconstruction, unused_slug))
        for record in graph.heads:
            self.admit(graph, record)
        view = self.view(graph)
        self.assertEqual([item.record.id for item in view.missing_sources()], ["lost", "slug"])
        self.assertIsNone(original.published_on)
        self.assertEqual(reconstruction.historical_dates.start, OLDEST)
        self.assertEqual(reconstruction.published_on, date(2026, 1, 3))
        self.assertEqual(first.restore_status(copy), "checksum_match")
        self.assertEqual(first.restore_status(copy + b"."), "changed")
        self.assertEqual(first.restore_status(None), "missing")
        self.assertEqual(second.restore_status(copy), "unknown")
        leads = view.archive_leads("first")
        self.assertIn(("second", ("original_url", "observed_credit", "overlapping_historical_dates")),
                      [(item.candidate.record.id, item.reasons) for item in leads])
        self.assertEqual(view.preservation_counts(), {"confirmed": 0, "provisional": 1, "rejected": 1, "unknown": 3})
        self.assertIn(b'"reproduction_rights":"unassessed"', export_reviewed(graph, self.journal, INDEX, self.requests(INDEX)))

    def test_unauthorized_sources_cannot_enter_indexes_or_influence_inferred_joins(self):
        records = (node("show", NodeKind.PERFORMANCE), node("visible", NodeKind.VJ), node("private", NodeKind.PERSON, "Private canary"),
                   edge("visible-role", "show", Predicate.VISUALS_BY, "visible", exclusive_slot="lead"),
                   edge("private-role", "show", Predicate.VISUALS_BY, "private", exclusive_slot="lead"))
        graph = CultureGraph(records)
        for record in (records[0], records[1]):
            self.admit(graph, record)
        self.admit(graph, records[2], source="restricted", access=(VIEW,))
        credited_source, _ = self.admit(graph, records[3], source="credit")
        self.admit(graph, records[4], source="restricted", access=(VIEW,))
        payload = export_reviewed(graph, self.journal, INDEX, self.requests(INDEX))
        self.assertNotIn(b"Private canary", payload)
        self.assertNotIn(b"private-role", payload)
        self.assertIn(b"visible-role", payload)
        self.assertEqual(len(self.view(graph).conflicts), 2)
        requests = self.requests(INDEX)
        requests[credited_source] = next(request for key, request in requests.items() if key != credited_source)
        self.assertEqual(graph.view(self.journal, INDEX, requests).edges("show"), ())
        with self.assertRaises(PermissionError):
            export_reviewed(graph, self.journal, VIEW, self.requests())
        self.journal.withdraw_source(credited_source, reviewer=ACTOR, reason="Fixture withdrawal.")
        self.assertNotIn(b"visible-role", export_reviewed(graph, self.journal, INDEX, self.requests(INDEX)))
        self.now += timedelta(days=31)
        self.assertEqual(export_reviewed(graph, self.journal, INDEX, self.requests(INDEX)), b"")

    def test_exact_record_revisions_and_independent_archive_matches(self):
        pubs = (node("original", NodeKind.PUBLICATION), node("new", NodeKind.PUBLICATION))
        archival = Preservation(id="reviewed-restoration", revision="r1", publication="new",
                                related_publication="original", form=PublicationForm.RECONSTRUCTION,
                                status=AssetStatus.AVAILABLE, match=MatchState.CONFIRMED)
        graph = CultureGraph((*pubs, archival))
        for item in pubs:
            self.admit(graph, item)
        self.admit(graph, archival, source="first-capture", publisher="Fixture curator")
        self.assertEqual(self.view(graph).preservation_counts()["confirmed"], 0)
        self.admit(graph, archival, source="second-capture", publisher="Independent fixture archivist", add_claim=False)
        self.assertEqual(self.view(graph).preservation_counts()["confirmed"], 1)
        changed_record = replace(archival, published_on=date(2025, 1, 1))
        reconstructed = CultureGraph((*pubs, changed_record))
        self.assertNotEqual(graph.claim(archival).key.id, reconstructed.claim(changed_record).key.id)
        self.assertEqual(self.view(reconstructed).preservation, ())

    def test_deterministic_incremental_rebuild_duplicate_links_and_supersedes_cycles(self):
        keys = (
            node("a", NodeKind.PUBLICATION, canonical_url="https://Stories.example.invalid/a"),
            node("b", NodeKind.PUBLICATION, canonical_url="https://stories.example.invalid/b/"),
            node("c", NodeKind.PUBLICATION, canonical_url="https://stories.example.invalid/b#previous"),
            node("d", NodeKind.PUBLICATION, canonical_url="https://stories.example.invalid:443/a/#this"),
            node("adj", NodeKind.PUBLICATION, canonical_url="https://stories.example.invalid/adj"),
        )
        links = tuple(edge(f"link-{key}", "a", Predicate.LINKS_TO, key) for key in ("b", "c", "d", "adj"))
        cycle = (edge("cycle-a", "a", Predicate.SUPERSEDES, "b"), edge("cycle-b", "b", Predicate.SUPERSEDES, "a"))
        complete = CultureGraph((*keys, *links, *cycle))
        incremental = CultureGraph(keys).updated((*links, *cycle))
        for record in complete.heads:
            self.admit(complete, record)
        self.assertEqual(pack_candidates(complete), pack_candidates(incremental))
        self.assertEqual(pack_candidates(parse_candidates(pack_candidates(complete))), pack_candidates(complete))
        self.assertEqual(export_reviewed(complete, self.journal, INDEX, self.requests(INDEX)),
                         export_reviewed(incremental, self.journal, INDEX, self.requests(INDEX)))
        view = self.view(complete)
        self.assertEqual([item.record.object for item in view.related_publications(
            "a", adjacent_urls=("https://stories.example.invalid/adj",))], ["b"])
        self.assertEqual({item.record.id for item in view.conflicts}, {"cycle-a", "cycle-b"})

    def test_strict_contract_rejects_reused_or_self_approved_records(self):
        record = node("show", NodeKind.PERFORMANCE)
        graph = CultureGraph((record,))
        fixture = json.loads(pack_candidates(graph))
        schema = json.loads((Path(__file__).parents[1] / "contracts" / "culture-record.schema.json").read_bytes())
        Draft202012Validator.check_schema(schema)
        check = Draft202012Validator(schema, format_checker=FormatChecker())
        self.assertTrue(check.is_valid(fixture))
        fixture_path = Path(__file__).parent / "fixtures" / "culture" / "synthetic.jsonl"
        data = fixture_path.read_bytes()
        for row in data.splitlines():
            check.validate(json.loads(row))
        self.assertEqual(pack_candidates(parse_candidates(data)), data)
        fixture["reviewer"] = ACTOR
        self.assertFalse(check.is_valid(fixture))
        with self.assertRaisesRegex(ValueError, "invalid_cultural_fields"):
            parse_candidates(json.dumps(fixture).encode())
        with self.assertRaisesRegex(ValueError, "duplicate_cultural_field"):
            parse_candidates(b'{"schema_version":1,"schema_version":1}')
        with self.assertRaisesRegex(ValueError, "cultural_revision_reused"):
            graph.updated((replace(record, dates=DateSpan(OLDEST, OLDEST)),))
        with self.assertRaisesRegex(ValueError, "invalid_cultural_revision_chain"):
            CultureGraph((replace(record, revision="r2", previous="r1"),))
        self.assertEqual(CultureGraph((edge("missing", "no-subject", Predicate.AUTHORED_BY, "no-actor"),))
                         .pending_records()[0].reason, "missing_endpoint")
