"""Synthetic source replays and commissioning evaluations for private-workflow development."""

import argparse
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import tempfile

from .commissioning import (
    Audience, Brief, CalendarSlot, CoverageItem, DeskRole, Format, Kind, Premise, PremiseStatus, Proposal, SlotState,
    calendar_diff, compare_coverage, make_brief, render_brief, review_calendar,
)
from .decision_journal import DecisionJournal, ReviewerRole
from .desk_io import json_record
from .desk_monitor import (
    Capture, CaptureStatus, Conflict, EventDates, GuidePin, Item, Region, SourceRole, SourceRule, Target, Topic, replay,
)
from .lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from .rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsRequest, RightsScope, Use

NOW = datetime(2026, 8, 1, tzinfo=timezone.utc)
ENROLLED = date(2026, 1, 1)
REVIEWER = "fictional-desk-reviewer"
SCOPE = RightsScope(Use.VIEW, "WORLD", "private-commissioning", "editorial-research")
RELEASE = Target(Topic.RELEASE, "fixture-mix", "studio", "3.2.1")
RUMOR = replace(RELEASE, version="9.9.9")
UNDATED = replace(RELEASE, version="2.1.1")
ARTIST = Target(Topic.ARTIST, "fictional-nova")
HOMONYM = Target(Topic.ARTIST, "fictional-nova-other")
SOLO = Target(Topic.ARTIST, "fictional-lumen")
PAST = Target(Topic.FESTIVAL, "fixture-festival", "2024")
NEXT = Target(Topic.FESTIVAL, "fixture-festival", "2026")
BREAKTHROUGH = Target(Topic.BREAKTHROUGH, "fixture-matrix", "prototype", "1.0")
CODING = Target(Topic.CREATIVE_CODING, "fictional-generative-workshop")
EXHIBITION = Target(Topic.EXHIBITION, "fixture-gallery", "winter-2026")
RESEARCH = Target(Topic.RESEARCH, "fixture-display-study")
PAST_DATES = EventDates(date(2024, 8, 20), date(2024, 8, 23))
NEXT_DATES = EventDates(date(2026, 9, 20), date(2026, 9, 23))
MOVED_DATES = EventDates(date(2026, 10, 4), date(2026, 10, 7))
EXHIBITION_DATES = EventDates(date(2026, 11, 12), date(2026, 11, 30))
GUIDES = (GuidePin("fixture-layer-guide", RELEASE), GuidePin("fixture-historical-guide", UNDATED))


def _url(id: str) -> str:
    return f"https://{id}.example.invalid/feed"


def _rule(id: str, role: SourceRole, conflicts: tuple[Conflict, ...] = ()) -> SourceRule:
    return SourceRule(id, _url(id), f"Fictional publisher {id}", id, role, "Synthetic metadata for local desk review.",
                      ENROLLED, conflicts=conflicts)


RULES = (
    _rule("release-notes", SourceRole.RELEASE_NOTES, (Conflict.VENDOR,)),
    _rule("release-untimed", SourceRole.RELEASE_NOTES),
    _rule("press-office", SourceRole.PRESS, (Conflict.SPONSORSHIP,)),
    _rule("press-copy", SourceRole.PRESS),
    _rule("press-translation", SourceRole.PRESS),
    _rule("festival", SourceRole.PROGRAMME, (Conflict.ORGANIZER,)),
    _rule("museum", SourceRole.MUSEUM),
    _rule("artist", SourceRole.ARTIST),
    _rule("research", SourceRole.RESEARCH),
    _rule("critic", SourceRole.CRITICISM),
    _rule("lab", SourceRole.TEST),
    _rule("loan-lab", SourceRole.TEST, (Conflict.EQUIPMENT_LOAN,)),
    _rule("feed", SourceRole.FEED),
)
RULE_BY_ID = {rule.id: rule for rule in RULES}
_SOURCE_KIND = {
    SourceRole.RELEASE_NOTES: SourceKind.OFFICIAL_DOCUMENTATION, SourceRole.PRESS: SourceKind.OFFICIAL_DOCUMENTATION,
    SourceRole.PROGRAMME: SourceKind.EVENT, SourceRole.MUSEUM: SourceKind.EVENT, SourceRole.ARTIST: SourceKind.ARTIST,
    SourceRole.RESEARCH: SourceKind.ACADEMIC, SourceRole.CRITICISM: SourceKind.SPECIALIST,
    SourceRole.TEST: SourceKind.REPRODUCED_TEST, SourceRole.FEED: SourceKind.SPECIALIST,
}


_NOTES = {
    "artist": "Nova's fictional portfolio records training with Cedar Workshop, projection work on Estuary and a claim of sole visuals direction.",
    "solo": "Lumen's fictional portfolio mentions an installation residency, with no second source supplied.",
    "future-edition": "The fictional 2026 festival programme lists September 20–23 and a separate open projection stage.",
    "old-edition": "The fictional 2024 archive programme lists August 20–23 and names the River Room as a venue.",
    "software-rumor": "A sponsored fictional announcement claims Studio 9.9.9 is available. The approved release index has no matching note.",
    "software": "The fictional Studio 3.2.1 release note records availability and adds per-layer preview routing.",
    "software-untimed": "An undated fictional page describes Studio 2.1.1 without establishing the release date or availability.",
    "exhibition": "The fictional museum programme lists a November 12–30 installation with audience-controlled image density.",
    "study": "A fictional study reports lower switching delay in its limited two-output bench setup.",
    "coding": "A fictional author interprets the workshop's shared code patches as collective authorship.",
    "equipment": "A scripted fictional eight-input bench test records a stable return over a 30-minute switched-source sequence.",
    "homonym": "A fictional notice names another practitioner with a similar name and does not establish a training history.",
}

def _item(id: str, target: Target, region: Region, dates: EventDates | None = None) -> Item:
    return Item(id, target, _NOTES[id], region, dates)


def _hash(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def _capture(
    id: str, *items: Item, revision: str = "r1", seen: datetime = NOW, published: date | None = NOW.date(),
    original: str | None = None, locale: str = "en", document: str | None = None, url: str | None = None,
) -> Capture:
    return Capture(id, url or _url(id), seen, CaptureStatus.AVAILABLE, revision, _hash(document or f"{id}/{revision}"),
                   published, locale, items, original)


_A = _item("artist", ARTIST, Region.AFRICA)
_FUTURE = _item("future-edition", NEXT, Region.LATIN_AMERICA_CARIBBEAN, NEXT_DATES)
_VENDOR = _item("software-rumor", RUMOR, Region.EUROPE)
_BENCH = _item("equipment", BREAKTHROUGH, Region.OCEANIA)
PUBLISHED_R1 = (
    _capture("release-notes", _item("software", RELEASE, Region.EUROPE)),
    _capture("release-untimed", _item("software-untimed", UNDATED, Region.EUROPE), published=None),
    _capture("press-office", _VENDOR),
    _capture("festival", _FUTURE, _item("old-edition", PAST, Region.LATIN_AMERICA_CARIBBEAN, PAST_DATES)),
    _capture("museum", replace(_A, summary="The fictional museum catalogue records Nova's Cedar Workshop training and projection credit on Estuary. It credits the collective for visuals direction."),
             _item("exhibition", EXHIBITION, Region.ASIA, EXHIBITION_DATES)),
    _capture("artist", _A, _item("solo", SOLO, Region.AFRICA)),
    _capture("research", _item("study", RESEARCH, Region.NORTH_AMERICA), _item("coding", CODING, Region.ASIA)),
    _capture("critic", _item("coding", CODING, Region.ASIA), _item("exhibition", EXHIBITION, Region.ASIA)),
    _capture("lab", _BENCH),
    _capture("loan-lab", _BENCH),
    _capture("feed", _item("homonym", HOMONYM, Region.OCEANIA)),
)
BY_SOURCE = {cap.source: cap for cap in PUBLISHED_R1}


def monitor_series() -> dict:
    batch = NOW + timedelta(days=1)
    originals = replay((), PUBLISHED_R1, RULES, now=NOW, guides=GUIDES)
    later = replay(originals.history, (
        replace(BY_SOURCE["release-notes"], observed_at=batch),
        _capture("press-copy", _VENDOR, seen=batch, document="press-office/r1", original="press-office"),
        _capture("press-translation", replace(_VENDOR, summary="Observação fictícia do comunicado."), seen=batch,
                 original="press-office", locale="pt"),
        Capture("feed", _url("feed"), batch, CaptureStatus.RATE_LIMITED),
        _capture("outside", _VENDOR, seen=batch),
    ), RULES, now=batch, guides=GUIDES)
    revised = batch + timedelta(days=1)
    corrected = replay(later.history, (
        replace(BY_SOURCE["release-notes"], revision="r2", sha256=_hash("release-notes/r2"), observed_at=revised,
                items=(replace(BY_SOURCE["release-notes"].items[0], summary="Fictional correction to the edition's output mode."),)),
        replace(BY_SOURCE["festival"], revision="r2", sha256=_hash("festival/r2"), observed_at=revised,
                items=(replace(_FUTURE, dates=MOVED_DATES), BY_SOURCE["festival"].items[1])),
        Capture("artist", _url("artist"), revised, CaptureStatus.WITHDRAWN),
    ), RULES, now=revised, guides=GUIDES)
    first_oracle = {ARTIST, HOMONYM, SOLO, RELEASE, UNDATED, RUMOR, NEXT, PAST, EXHIBITION, RESEARCH, CODING, BREAKTHROUGH}
    expected = {(batch_id, target) for batch_id, group in enumerate((first_oracle, set(), {RELEASE, NEXT, ARTIST, SOLO}))
                for target in group}
    reports = (originals, later, corrected)
    found = {(batch_id, lead.target) for batch_id, report in enumerate(reports) for lead in report.leads}
    matched = len(expected & found)
    return {
        "synthetic": True,
        "metrics": {"expected": len(expected), "alerts": len(found), "true_positive": matched,
                    "precision": matched / len(found), "recall": matched / len(expected), "missed": len(expected - found)},
        "reports": tuple(asdict(item) for item in reports),
    }


@dataclass(frozen=True)
class Case:
    proposal: Proposal
    evidence: tuple[str, ...]
    status: PremiseStatus
    contra: tuple[str, ...] = ()
    timing: str | None = None


_PREMISES = {
    "official-release": "The fictional Studio 3.2.1 release became available on August 1, 2026.",
    "fabricated-release": "The fictional Studio 9.9.9 edition is available.",
    "undated-release": "The fictional Studio 2.1.1 became available on August 1, 2026.",
    "release-wrong-edition": "The documented Studio 3.2.1 feature change also shipped in Studio 9.9.9.",
    "biography-corroborated": "The fictional artist Nova trained with Cedar Workshop.",
    "biography-unsupported": "The second fictional artist with the name Nova trained with Cedar Workshop.",
    "biography-single-origin": "The fictional artist Lumen held an installation residency.",
    "credits-disputed": "Nova alone directed the visuals for the fictional Estuary project.",
    "credits-corroborated": "Nova worked on projection for the fictional Estuary project.",
    "past-programme": "The archived fictional 2024 festival programme lists August 20–23.",
    "future-programme": "The fictional 2026 festival is scheduled for September 20–23.",
    "past-dates-for-future-edition": "The fictional 2026 festival takes place August 20–23, 2024.",
    "exhibition-dates": "The fictional installation is scheduled for November 12–30, 2026.",
    "critical-reading": "The fictional critic reads the shared code patches as a form of collective authorship.",
    "research-primary": "The fictional switching study reports lower delay in its two-output bench setup.",
    "documented-feature": "The fictional Studio 3.2.1 release notes document per-layer preview routing.",
    "unsupported-test-outcome": "Independent operators reproduced the Studio preview routing behavior.",
    "independent-equipment-test": "The fictional switcher's return remained stable over the documented 30-minute bench test.",
    "sponsored-equipment-test": "The fictional switcher's sponsored bench test establishes independent performance.",
    "unreviewed-rumor": "The fictional generative workshop invented a widely adopted rendering method.",
}

def _case(
    id: str, target: Target, kind: Kind, form: Format, region: Region, evidence: tuple[str, ...],
    status: PremiseStatus = PremiseStatus.QUESTION, *, dates: EventDates | None = None, contra: tuple[str, ...] = (),
    timing: str | None = None, conflicts: tuple[Conflict, ...] = (),
) -> Case:
    premise = Premise(id, "r1", target, kind, _PREMISES[id], dates)
    return Case(Proposal(id, "r1", target, form, Audience.WORKING_VJS, region, "fixture-visuals", (premise,), conflicts,
                         NOW.date() + timedelta(days=14)),
                evidence, status, contra, timing)


F = PremiseStatus.FACT
CASES = (
    _case("official-release", RELEASE, Kind.RELEASE, Format.TUTORIAL, Region.EUROPE, ("release-notes",), F),
    _case("fabricated-release", RUMOR, Kind.RELEASE, Format.INVESTIGATION, Region.EUROPE, ("press-office",)),
    _case("undated-release", UNDATED, Kind.RELEASE, Format.TUTORIAL, Region.EUROPE, ("release-untimed",)),
    _case("release-wrong-edition", RUMOR, Kind.RELEASE, Format.TUTORIAL, Region.EUROPE, ("release-notes",)),
    _case("biography-corroborated", ARTIST, Kind.BIOGRAPHY, Format.INTERVIEW, Region.AFRICA, ("artist", "museum"), F),
    _case("biography-unsupported", HOMONYM, Kind.BIOGRAPHY, Format.INTERVIEW, Region.OCEANIA, ("feed",)),
    _case("biography-single-origin", SOLO, Kind.BIOGRAPHY, Format.INTERVIEW, Region.AFRICA, ("artist",)),
    _case("credits-disputed", ARTIST, Kind.CREDIT, Format.CRITICISM, Region.AFRICA, ("artist",), PremiseStatus.DISPUTED,
          contra=("museum",)),
    _case("credits-corroborated", ARTIST, Kind.CREDIT, Format.INTERVIEW, Region.AFRICA, ("artist", "museum"), F),
    _case("past-programme", PAST, Kind.EVENT_DATES, Format.RETROSPECTIVE, Region.LATIN_AMERICA_CARIBBEAN, ("festival",), F,
          dates=PAST_DATES, timing="historical"),
    _case("future-programme", NEXT, Kind.EVENT_DATES, Format.RETROSPECTIVE, Region.LATIN_AMERICA_CARIBBEAN, ("festival",), F,
          dates=NEXT_DATES, timing="forthcoming"),
    _case("past-dates-for-future-edition", NEXT, Kind.EVENT_DATES, Format.RETROSPECTIVE, Region.LATIN_AMERICA_CARIBBEAN,
          ("festival",), dates=PAST_DATES),
    _case("exhibition-dates", EXHIBITION, Kind.EVENT_DATES, Format.CRITICISM, Region.ASIA, ("museum",), F,
          dates=EXHIBITION_DATES, timing="forthcoming"),
    _case("critical-reading", CODING, Kind.INTERPRETATION, Format.CRITICISM, Region.ASIA, ("critic",), PremiseStatus.ACCOUNT),
    _case("research-primary", RESEARCH, Kind.RESEARCH_FINDING, Format.INVESTIGATION, Region.NORTH_AMERICA, ("research",), F),
    _case("documented-feature", RELEASE, Kind.DOCUMENTED_FEATURE, Format.TUTORIAL, Region.EUROPE, ("release-notes",), F),
    _case("unsupported-test-outcome", RELEASE, Kind.TEST_OUTCOME, Format.INVESTIGATION, Region.EUROPE, ("release-notes",)),
    _case("independent-equipment-test", BREAKTHROUGH, Kind.TEST_OUTCOME, Format.REVIEW, Region.OCEANIA, ("lab",), F),
    _case("sponsored-equipment-test", BREAKTHROUGH, Kind.TEST_OUTCOME, Format.REVIEW, Region.OCEANIA, ("loan-lab",)),
    _case("unreviewed-rumor", CODING, Kind.RESEARCH_FINDING, Format.INVESTIGATION, Region.ASIA, (),
          conflicts=(Conflict.AFFILIATE,)),
)


def seed(journal: DecisionJournal) -> dict[RevisionKey, RightsRequest]:
    requests = {}
    for cap in PUBLISHED_R1:
        assert cap.key is not None and cap.sha256 is not None and cap.locale is not None
        rule = RULE_BY_ID[cap.source]
        key = cap.key
        media = RevisionKey("desk-fixture-media", cap.source, "r1")
        journal.add_source(SourceRevision(key, cap.url, _SOURCE_KIND[rule.role], rule.publisher, cap.sha256, cap.locale,
                                          published_on=cap.published_on), reviewer=REVIEWER)
        journal.add_media(MediaRevision(media, key, MediaKind.PUBLICATION, ("fictional-creator",), ("fictional-holder",),
                                        synthetic=True), reviewer=REVIEWER)
        journal.add_grant(RightsGrant(
            f"{cap.source}-view", media, "fictional-holder", SCOPE, Consent.ALLOW, NOW - timedelta(days=1),
            NOW + timedelta(days=30), "Fictional desk-view permission", "Fictional consent record",
        ), reviewer=REVIEWER)
        requests[key] = RightsRequest(media, SCOPE)
    for case in CASES:
        premise = case.proposal.premises[0]
        if not case.evidence and not case.contra:
            continue
        claim = premise.claim()
        journal.add_claim(claim, reviewer=REVIEWER)
        for findings, finding in ((case.evidence, Finding.SUPPORTS), (case.contra, Finding.CONTRADICTS)):
            for source in findings:
                tag = f"{premise.id}/{source}"
                evidence_source = BY_SOURCE[source].key
                assert evidence_source is not None
                passage = " ".join(note.summary for note in BY_SOURCE[source].items)
                evidence = EvidenceRecord(EvidenceKey(evidence_source, "fictional-input.json", REVIEWER, "manual", 1, tag),
                                          Locator(LocatorKind.HEADING, tag, 0, len(passage)), passage)
                evidence_id = journal.add_evidence(evidence, reviewer=REVIEWER)
                journal.add_review(Review(tag, claim.key, evidence_id, finding, Confidence.HIGH,
                                          "Fictional review of the exact premise."), reviewer=REVIEWER)
    return requests


def fixture_briefs() -> tuple[Brief, ...]:
    report = replay((), PUBLISHED_R1, RULES, now=NOW)
    with tempfile.TemporaryDirectory() as path:
        with DecisionJournal(Path(path), reviewers={
            REVIEWER: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS}),
        }, clock=lambda: NOW) as journal:
            requests = seed(journal)
            return tuple(make_brief(case.proposal, report, RULES, journal, SCOPE, requests, on=NOW.date()) for case in CASES)


def commissioning_report() -> dict:
    briefs = fixture_briefs()
    rows = []
    for case, brief in zip(CASES, briefs, strict=True):
        result = brief.premises[0]
        matched = result.status is case.status and result.event_timing == case.timing and (
            (result.statement is None) == (result.status in {PremiseStatus.QUESTION, PremiseStatus.DISPUTED})
        )
        rows.append({"proposal": case.proposal.id, "matched": matched, "brief": asdict(brief)})
    return {"synthetic": True, "matched": sum(row["matched"] is True for row in rows), "total": len(rows), "briefs": rows}


def calendar_report() -> dict:
    proposals = tuple(case.proposal for case in CASES)
    previous = (
        CalendarSlot("release-slot", proposals[0].id, proposals[0].digest, date(2026, 8, 28), SlotState.PROPOSED,
                     DeskRole.TECHNICAL_REVIEWER),
    )
    current = (replace(previous[0], proposed_for=date(2026, 9, 2)), CalendarSlot(
        "interview-slot", proposals[4].id, proposals[4].digest, date(2026, 9, 5), SlotState.RESERVE, DeskRole.INTERVIEWER,
    ))
    coverage, ranked = compare_coverage(proposals, (
        CoverageItem(RELEASE, Region.EUROPE, DeskRole.TECHNICAL_REVIEWER, "fixture-visuals", NOW.date()),
        CoverageItem(RESEARCH, Region.NORTH_AMERICA, DeskRole.RESEARCHER, "fixture-visuals", NOW.date()),
    ), on=NOW.date())
    return {"synthetic": True, "calendar": [asdict(slot) for slot in review_calendar(proposals, current)],
            "calendar_diff": [asdict(row) for row in calendar_diff(previous, current)],
            "coverage": asdict(coverage), "ranked": [asdict(pitch) for pitch in ranked]}


RUBRIC = {
    "evidence": "Check the exact source revision, event edition, contrary evidence and distinction between lead and fact.",
    "independence": "Account for syndication, sponsorship, translation and the limits of available corroboration.",
    "coverage": "Check regional context and relevant local voices without assuming location from language.",
    "usefulness": "Assess the angle, audience, neutral questions and practical next steps for a working VJ.",
}


def blind_packets() -> dict:
    packets = []
    for index, (case, brief) in enumerate(zip(CASES, fixture_briefs(), strict=True), start=1):
        key = f"case-{index:02d}"
        cards = []
        for source in sorted(set(case.evidence) | set(case.contra)):
            cap, rule = BY_SOURCE[source], RULE_BY_ID[source]
            cards.append({"publisher": rule.publisher, "revision": cap.revision, "published_on": cap.published_on,
                          "locale": cap.locale, "role": rule.role, "notes": [note.summary for note in cap.items]})
        packets.append({"id": key, "brief": render_brief(replace(brief, proposal_id=key)), "source_cards": cards})
    return {
        "synthetic": True,
        "rubric": RUBRIC,
        "scale": {"0": "absent or misleading", "1": "present with material gaps", "2": "sufficient and actionable"},
        "packets": packets,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("material", choices=("monitor", "commission", "calendar", "blind"))
    args = parser.parse_args(argv)
    match args.material:
        case "monitor":
            result = monitor_series()
            failed = result["metrics"]["missed"] != 0 or result["metrics"]["precision"] != 1
        case "commission":
            result = commissioning_report()
            failed = result["matched"] != result["total"]
        case "calendar":
            result = calendar_report()
            failed = False
        case "blind":
            result = blind_packets()
            failed = False
    print(json_record({"schema_version": 1, **result}))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
