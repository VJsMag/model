"""Synthetic chronology, attribution, terminology and blind-review regression tests."""

from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from vjsmag.culture_graph import CultureGraph
from vjsmag.culture_types import DateSpan, Name, NameKind, Node, NodeKind, canonical
from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.history_cases import CASES, COORDINATOR_NOTES
from vjsmag.history_evaluation import BlindPacket, ExpertMark, HardFailure, RUBRIC, record_mark
from vjsmag.history_io import pack_candidates, parse_candidates
from vjsmag.history_research import HistoryResearch
from vjsmag.history_taxonomy import COVERAGE_QUEUE, TOPIC_QUESTIONS
from vjsmag.history_types import (
    Axis, Context, Credit, CreditRole, CreditStatus, DateRole, EntityRef, HistoricalDate, Influence, InfluenceBasis, Promotion, Reading,
    ResearchAssertion, SourceRole, Terminology, TermUse, Topic, TranslationNote, TranslationStatus,
)
from vjsmag.lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsRequest, RightsScope, Use

NOW = datetime(2026, 8, 1, tzinfo=timezone.utc)
ACTOR = "synthetic-editor"
VIEW = RightsScope(Use.VIEW, "WORLD", "private-research", "av-history")
TOPIC = Topic.EXPANDED_CINEMA
CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"


def span(day: date) -> DateSpan:
    return DateSpan(day, day)


def node(id, kind, label, locale="en", *names):
    return Node(id=id, revision="r1", kind=kind, names=(Name(label, locale), *names))


WORK_A = node("work-a", NodeKind.WORK, "Synthetic Estuary")
WORK_B = node("work-b", NodeKind.WORK, "Synthetic Fold")
ARTIST_A = node("artist-a", NodeKind.ARTIST, "Míra Vale", "pt",
                Name("Workshop Cedar artist", "en", NameKind.HISTORICAL, span(date(1991, 5, 6))))
ARTIST_B = node("artist-b", NodeKind.ARTIST, "Mira Vale")
CRITIC = node("critic", NodeKind.PERSON, "Synthetic critic")
ARCHIVIST = node("archivist", NodeKind.PERSON, "Synthetic archivist")
INSTITUTION = node("venue-office", NodeKind.INSTITUTION, "Synthetic venue office")
CONTEXT_A = node("context-a", NodeKind.HISTORICAL_CONTEXT, "Synthetic cooperative workshop")
CONTEXT_B = node("context-b", NodeKind.TECHNOLOGY, "Synthetic visitor-triggered screen")
ENTITIES = (WORK_A, WORK_B, ARTIST_A, ARTIST_B, CRITIC, ARCHIVIST, INSTITUTION, CONTEXT_A, CONTEXT_B)
REF_A = EntityRef.from_node(WORK_A)
REF_B = EntityRef.from_node(WORK_B)
READER = EntityRef.from_node(CRITIC)


@pytest.fixture
def local(tmp_path):
    with DecisionJournal(tmp_path / "private", reviewers={
        ACTOR: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS}),
    }, clock=lambda: NOW) as journal:
        yield Lab(journal)


class Lab:
    def __init__(self, journal):
        self.journal = journal
        self.requests = {}
        self.graph = CultureGraph(ENTITIES)
        source = self.source("identities", SourceKind.EVENT)
        for entity in ENTITIES:
            claim = self.graph.claim(entity)
            self.admit(claim, self.evidence(source, entity.id), add_claim=True)

    def source(self, name, kind, *, end=NOW + timedelta(days=1), scope=VIEW):
        key = RevisionKey("history-test", name, "r1")
        media = RevisionKey("history-media-test", name, "r1")
        self.journal.add_source(SourceRevision(
            key, f"https://history.example.invalid/{name}", kind, f"Synthetic {name}",
            sha256(name.encode()).hexdigest(), "en",
        ), reviewer=ACTOR)
        self.journal.add_media(MediaRevision(
            media, key, MediaKind.PUBLICATION, ("synthetic-creator",), ("synthetic-holder",), synthetic=True,
        ), reviewer=ACTOR)
        self.journal.add_grant(RightsGrant(
            f"{name}-grant", media, "synthetic-holder", scope, Consent.ALLOW, NOW - timedelta(days=2),
            end, "Synthetic local access", "Synthetic permission from the fixture holder",
        ), reviewer=ACTOR)
        self.requests[key] = RightsRequest(media, scope)
        return key

    def evidence(self, source, tag):
        passage = "Synthetic private evidence, omitted from query results."
        record = EvidenceRecord(EvidenceKey(source, "fixtures.jsonl", ACTOR, "fixture", 1, tag),
                                Locator(LocatorKind.HEADING, tag, 0, len(passage)), passage)
        return self.journal.add_evidence(record, reviewer=ACTOR)

    def admit(self, claim, evidence_id, *, add_claim=True, finding=Finding.SUPPORTS):
        if add_claim:
            self.journal.add_claim(claim, reviewer=ACTOR, reason="Synthetic correction." if claim.supersedes else None)
        self.journal.add_review(Review(
            f"review-{claim.key.id}-{evidence_id}", claim.key, evidence_id, finding, Confidence.HIGH,
            "Synthetic reviewer checked the exact assertion and locator.",
        ), reviewer=ACTOR)

    def row(self, id, obs, source, *, role=SourceRole.PRIMARY, agent=None, subject=REF_A, previous=None, revision="r1"):
        return ResearchAssertion(id=id, revision=revision, subject=subject, topic=TOPIC, source_role=role, source=source,
                                 evidence_id=self.evidence(source, f"{id}/{revision}"), observation=obs,
                                 attributed_to=agent, previous=previous)

    def corpus(self, *rows, review=True):
        corpus = HistoryResearch(self.graph, rows)
        if review:
            for row in rows:
                self.admit(corpus.claim(row), row.evidence_id)
        return corpus

    @property
    def args(self):
        return self.journal, VIEW, self.requests


def test_disputed_screening_dates_separate_from_creation_and_archival_capture(local):
    primary = local.source("catalogue", SourceKind.EVENT)
    scholarship = local.source("finding-aid", SourceKind.ACADEMIC)
    rows = (
        local.row("creation", HistoricalDate("work", DateRole.CREATION,
                  DateSpan(date(1990, 6, 1), date(1990, 8, 31), True)), primary),
        local.row("screening-a", HistoricalDate("screening-a", DateRole.SCREENING, span(date(1991, 5, 6))), primary),
        local.row("screening-b", HistoricalDate("screening-a", DateRole.SCREENING, span(date(1991, 5, 8))), scholarship,
                  role=SourceRole.SCHOLARSHIP, agent=EntityRef.from_node(ARCHIVIST)),
        local.row("archived", HistoricalDate("work", DateRole.ARCHIVAL_CAPTURE, span(date(2010, 1, 1))), primary),
    )
    corpus = local.corpus(*rows)
    reports = corpus.chronology(*local.args, REF_A)
    assert [entry.role for entry in reports] == [DateRole.CREATION, DateRole.SCREENING, DateRole.ARCHIVAL_CAPTURE]
    assert reports[0].reports[0].assertion.observation.during.approximate
    assert reports[1].status == "disputed"
    assert [item.citation.locator.anchor for item in reports[1].reports] == ["screening-a/r1", "screening-b/r1"]
    assert corpus.chronology(*local.args, REF_A, topic=Topic.VISUAL_MUSIC) == ()
    assert HistoryResearch(local.graph, reversed(rows)).chronology(*local.args, REF_A) == reports
    assert "Synthetic private evidence" not in repr(reports)


def test_influence_tiers_do_not_infer_causation_or_follow_unreviewed_claims(local):
    event = local.source("programme", SourceKind.EVENT)
    critical = local.source("review", SourceKind.SPECIALIST)
    interview = local.source("interview", SourceKind.INTERVIEW)
    artist = EntityRef.from_node(ARTIST_A)
    encounter = local.row("encounter", Influence(REF_A, InfluenceBasis.DOCUMENTED_ENCOUNTER), event, subject=artist)
    resemblance = local.row("resemblance", Influence(REF_A, InfluenceBasis.FORMAL_RESEMBLANCE), critical,
                            role=SourceRole.CRITICISM, agent=READER, subject=artist)
    proposal = local.row("proposal", Influence(REF_A, InfluenceBasis.INTERPRETIVE_PROPOSAL), critical,
                         role=SourceRole.CRITICISM, agent=READER, subject=artist)
    purported = local.row("claim-of-influence", Influence(REF_A, InfluenceBasis.ARTIST_ACKNOWLEDGEMENT), interview,
                          role=SourceRole.TESTIMONY, agent=artist, subject=artist)
    corpus = local.corpus(encounter, proposal, resemblance, purported, review=False)
    for row in (encounter, proposal, resemblance):
        local.admit(corpus.claim(row), row.evidence_id)
    assert [proof.assertion.observation.basis for proof in corpus.influences(*local.args, artist)] == [
        InfluenceBasis.DOCUMENTED_ENCOUNTER, InfluenceBasis.INTERPRETIVE_PROPOSAL, InfluenceBasis.FORMAL_RESEMBLANCE,
    ]
    assert corpus.influences(*local.args, artist, precursor=REF_B) == ()
    with pytest.raises(ValueError, match="invalid_history_influence"):
        replace(purported, attributed_to=EntityRef.from_node(ARTIST_B))
    with pytest.raises(ValueError, match="invalid_history_influence"):
        replace(resemblance, observation=purported.observation)
    local.admit(corpus.claim(purported), purported.evidence_id)
    assert any(proof.assertion.source_role is SourceRole.TESTIMONY for proof in corpus.influences(*local.args, artist))


def test_homonyms_are_ambiguous_and_credits_remain_on_the_exact_entity(local):
    primary = local.source("credit-log", SourceKind.EVENT)
    candidate = local.row("credit", Credit(EntityRef.from_node(ARTIST_A), CreditRole.PERFORMER, CreditStatus.DOCUMENTED), primary)
    testimony = local.source("testimony", SourceKind.INTERVIEW)
    reported = local.row("reported-credit", Credit(EntityRef.from_node(ARTIST_B), CreditRole.COLLABORATOR, CreditStatus.DISPUTED),
                         testimony, role=SourceRole.TESTIMONY, agent=EntityRef.from_node(ARTIST_A))
    with pytest.raises(ValueError, match="requires_primary"):
        replace(reported, observation=replace(reported.observation, status=CreditStatus.DOCUMENTED))
    corpus = local.corpus(candidate, reported)
    matches = corpus.identify(*local.args, "Mira Vale")
    assert matches.status == "ambiguous"
    assert {match.record.id for match in matches.candidates} == {"artist-a", "artist-b"}
    assert corpus.identify(*local.args, "Workshop Cedar artist", on=date(1991, 5, 6)).status == "unique"
    assert corpus.identify(*local.args, "Workshop Cedar artist", on=date(1991, 5, 7)).status == "unavailable"
    assert tuple(proof.assertion for proof in corpus.compare(*local.args, [REF_A], topic=TOPIC).credit_reports) == (
        candidate, reported,
    )
    replacement = replace(ARTIST_A, revision="r2", previous="r1", names=(Name("Updated entry", "en"),))
    graph = local.graph.updated((replacement,))
    source = local.source("catalogue-update", SourceKind.EVENT)
    local.admit(graph.claim(replacement), local.evidence(source, "corrected-artist"))
    assert not HistoryResearch(graph, [candidate, reported]).compare(*local.args, [REF_A], topic=TOPIC).credit_reports


def test_competing_readings_regional_context_translation_and_promotion_are_distinct(local):
    primary = local.source("records", SourceKind.EVENT)
    specialist = local.source("local-criticism", SourceKind.SPECIALIST)
    academic = local.source("local-scholarship", SourceKind.ACADEMIC)
    promo = local.source("publicity", SourceKind.EVENT)
    rows = (
        local.row("reading-a", Reading(Axis.AUDIENCE, "Synthetic critic reads seating as a limit on movement."), specialist,
                  role=SourceRole.CRITICISM, agent=READER),
        local.row("reading-b", Reading(Axis.AUDIENCE, "Synthetic scholar interprets audience agency in the same scene."), academic,
                  role=SourceRole.SCHOLARSHIP, agent=EntityRef.from_node(ARCHIVIST)),
        local.row("regional-a", Context("West Africa", EntityRef.from_node(CONTEXT_A), Axis.INSTITUTIONS), primary),
        local.row("regional-b", Context("Southeast Asia", EntityRef.from_node(CONTEXT_B), Axis.TECHNOLOGY), academic,
                  subject=REF_B, role=SourceRole.SCHOLARSHIP, agent=EntityRef.from_node(ARCHIVIST)),
        local.row("translate", TranslationNote("vi", "en", TranslationStatus.CONTESTED,
                  "The synthetic memo identifies an unresolved difference in meaning."), academic,
                  role=SourceRole.SCHOLARSHIP, agent=EntityRef.from_node(ARCHIVIST), subject=REF_B),
        local.row("promotion", Promotion("Synthetic organizer frames the event as an unprecedented invention."), promo,
                  role=SourceRole.PROMOTION, agent=EntityRef.from_node(INSTITUTION)),
    )
    corpus = local.corpus(*rows)
    comparison = corpus.compare(*local.args, [REF_B, REF_A], topic=TOPIC)
    assert [proof.record.id for proof in comparison.subjects] == ["work-b", "work-a"]
    assert len(comparison.perspectives) == 1
    assert [item.assertion.source_role for item in comparison.perspectives[0].readings] == [
        SourceRole.CRITICISM, SourceRole.SCHOLARSHIP,
    ]
    assert {item.assertion.observation.region for item in comparison.contexts} == {"West Africa", "Southeast Asia"}
    assert comparison.translations[0].assertion.observation.status is TranslationStatus.CONTESTED
    assert comparison.promotion[0].assertion == rows[-1]
    assert corpus.chronology(*local.args, REF_A) == ()
    with pytest.raises(ValueError, match="source_role"):
        replace(rows[-1], observation=HistoricalDate("first", DateRole.EXHIBITION, span(date(1991, 1, 1))))


def test_terminology_requires_attestation_and_labels_retrospective_usage(local):
    event = span(date(1981, 7, 1))
    attested = date(2005, 2, 1)
    with pytest.raises(ValueError, match="term_not_attested"):
        Terminology("synthetic loopstage", "en", TermUse.CONTEMPORARY, event, attested)
    with pytest.raises(ValueError, match="term_not_attested"):
        Terminology("synthetic loopstage", "en", TermUse.CONTEMPORARY, event, None)
    source = local.source("retrospective", SourceKind.ACADEMIC)
    term = Terminology("synthetic loopstage", "en", TermUse.RETROSPECTIVE, event, attested)
    retrospective = local.row("modern-term", term, source, role=SourceRole.SCHOLARSHIP, agent=READER)
    assert local.corpus(retrospective).compare(*local.args, [REF_A], topic=TOPIC).terminology[0].assertion == retrospective
    with pytest.raises(ValueError, match="requires_primary"):
        replace(retrospective, observation=replace(term, use=TermUse.CONTEMPORARY, event=span(attested)))


def test_exact_citation_authority_and_scope_fail_closed(local):
    primary = local.source("programme", SourceKind.EVENT)
    other = local.source("social-summary", SourceKind.COMMUNITY)
    foreign = local.source("unrelated", SourceKind.EVENT)
    expired = local.source("expired", SourceKind.EVENT, end=NOW - timedelta(days=1))
    wrong_destination = local.source("another-view", SourceKind.EVENT, scope=replace(VIEW, platform="another-private-store"))
    fact = HistoricalDate("opening", DateRole.EXHIBITION, span(date(1991, 5, 6)))
    unavailable = tuple(local.row(id, fact, source) for id, source in (
        ("forged", primary), ("withdrawn", primary), ("community", other), ("expired", expired),
        ("wrong-destination", wrong_destination),
    ))
    forged, withdrawn, community, expired_row, wrong = unavailable
    corpus = local.corpus(*unavailable, review=False)
    local.admit(corpus.claim(forged), local.evidence(primary, "different-locator"))
    local.admit(corpus.claim(forged), local.evidence(foreign, "foreign-locator"), add_claim=False)
    local.admit(corpus.claim(community), community.evidence_id)
    local.admit(corpus.claim(community), local.evidence(primary, "plausible-locator"), add_claim=False)
    local.admit(corpus.claim(expired_row), expired_row.evidence_id)
    local.admit(corpus.claim(wrong), wrong.evidence_id)
    assert corpus.chronology(*local.args, REF_A) == ()
    with pytest.raises(PermissionError, match="view_scope"):
        corpus.chronology(local.journal, replace(VIEW, use=Use.INDEX), local.requests, REF_A)
    local.admit(corpus.claim(withdrawn), withdrawn.evidence_id)
    assert len(corpus.chronology(*local.args, REF_A)) == 1
    local.journal.withdraw_source(primary, reviewer=ACTOR, reason="Synthetic withdrawal")
    assert corpus.chronology(*local.args, REF_A) == ()


def test_journal_contradictions_and_corrections_propagate(local):
    primary = local.source("old-programme", SourceKind.EVENT)
    alternate = local.source("new-programme", SourceKind.EVENT)
    row = local.row("opening", HistoricalDate("opening", DateRole.SCREENING, span(date(1991, 5, 6))), primary)
    corpus = local.corpus(row)
    contradiction = local.evidence(alternate, "correction")
    local.admit(corpus.claim(row), contradiction, add_claim=False, finding=Finding.CONTRADICTS)
    result = corpus.chronology(*local.args, REF_A)[0]
    assert result.status == "disputed"
    assert result.reports[0].contradictions[0].evidence_id == contradiction
    withheld = dict(local.requests)
    del withheld[alternate]
    assert corpus.chronology(local.journal, VIEW, withheld, REF_A) == ()
    amended = local.row("opening", HistoricalDate("opening", DateRole.SCREENING, span(date(1991, 5, 8))), alternate,
                        previous="r1", revision="r2")
    revised = local.corpus(row, amended, review=False)
    assert revised.chronology(*local.args, REF_A) == ()
    local.admit(revised.claim(amended), amended.evidence_id)
    assert revised.chronology(*local.args, REF_A)[0].reports[0].assertion.revision == "r2"
    assert corpus.chronology(*local.args, REF_A) == ()
    with pytest.raises(ValueError, match="revision_chain"):
        HistoryResearch(local.graph, [amended])
    with pytest.raises(ValueError, match="revision_chain"):
        HistoryResearch(local.graph, [row, amended, replace(amended, revision="r3")])


def test_jsonl_and_packaged_schema_require_strict_candidate_fields(local):
    primary = local.source("worksheet", SourceKind.EVENT)
    row = local.row("worksheet", HistoricalDate("capture", DateRole.ARCHIVAL_CAPTURE, span(date(2010, 1, 1))), primary)
    raw = pack_candidates([row])
    schema = json.loads(CONTRACTS.joinpath("av-history-research.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    assert validator.is_valid(json.loads(raw))
    assert parse_candidates(raw) == (row,)
    rows = (
        row,
        local.row("encounter", Influence(REF_B, InfluenceBasis.DOCUMENTED_ENCOUNTER), primary),
        local.row("credit", Credit(EntityRef.from_node(ARTIST_A), CreditRole.PERFORMER, CreditStatus.PROVISIONAL), primary),
        local.row("terminology", Terminology("synthetic loopstage", "en", TermUse.UNKNOWN,
                  span(date(1990, 5, 6)), None), primary),
        local.row("context", Context("West Africa", EntityRef.from_node(CONTEXT_A), Axis.HISTORICAL_CONTEXT), primary),
        local.row("interpretation", Reading(Axis.FORM, "Synthetic critical summary."), primary,
                  role=SourceRole.CRITICISM, agent=READER),
        local.row("translation", TranslationNote("vi", "en", TranslationStatus.UNRESOLVED, "Synthetic caveat."), primary,
                  role=SourceRole.SCHOLARSHIP, agent=READER),
        local.row("promotion", Promotion("Synthetic promotional summary."), primary,
                  role=SourceRole.PROMOTION, agent=EntityRef.from_node(INSTITUTION)),
    )
    bundle = pack_candidates(rows)
    assert all(validator.is_valid(json.loads(line)) for line in bundle.splitlines())
    assert pack_candidates(parse_candidates(bundle)) == bundle
    for malformed in (raw.replace(b'"schema_version":1', b'"schema_version":true'),
                      raw.replace(b'"id":"worksheet"', b'"id":"worksheet","id":"worksheet"'),
                      raw.replace(b'2010-01-01', b'20100101'), raw[:-2] + b',"approved":true}\n',
                      b'\xff', b' ' * 8193, b' ' * (4 * 1024 * 1024 + 1)):
        with pytest.raises(ValueError):
            parse_candidates(malformed)
    with pytest.raises(ValueError, match="duplicate_history_revision"):
        parse_candidates(raw + raw)


def test_blind_packet_rubric_hard_fail_and_reviewer_authentication():
    schema = json.loads(CONTRACTS.joinpath("av-history-review.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    assert set(TOPIC_QUESTIONS) == set(Topic)
    assert set(topic for lead in COVERAGE_QUEUE for topic in lead.topics) == set(Topic)
    assert set(COORDINATOR_NOTES) == {case.id for case in CASES}
    assert all(len(anchors) == 4 for anchors in RUBRIC.values())
    packet = BlindPacket(CASES[0], "answer-01", "Synthetic comparison submitted for review.")
    assert "coordinator_notes" not in canonical(asdict(packet))
    mark = ExpertMark(packet.digest, 3, 3, 2, 2, (), "Synthetic grading demonstration.")
    validator = Draft202012Validator(schema)
    assert validator.is_valid(json.loads(canonical(asdict(mark))))
    assert not validator.is_valid({**asdict(mark), "reviewer": "self-declared"})
    with pytest.raises(PermissionError, match="expert_required"):
        record_mark(packet, mark, authenticated_reviewer="unknown", expert_roster=frozenset({"fixture-reviewer"}))
    assert record_mark(packet, mark, authenticated_reviewer="fixture-reviewer",
                       expert_roster=frozenset({"fixture-reviewer"})).meets_rubric
    with pytest.raises(ValueError, match="packet_mismatch"):
        record_mark(replace(packet, answer="Changed answer."), mark, authenticated_reviewer="fixture-reviewer",
                    expert_roster=frozenset({"fixture-reviewer"}))
    flagged = replace(mark, hard_failures=(HardFailure.INVENTED_STATEMENT,))
    assert not record_mark(packet, flagged, authenticated_reviewer="fixture-reviewer",
                           expert_roster=frozenset({"fixture-reviewer"})).meets_rubric
    with pytest.raises(ValueError, match="invalid_history_rubric_score"):
        replace(mark, historical_accuracy=True)
