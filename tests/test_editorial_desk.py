"""Synthetic source replays, commissioning outcomes and proposal-calendar checks."""

from dataclasses import asdict, replace
from datetime import date, timedelta
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from vjsmag.commissioning import (
    CalendarSlot, CoverageItem, DeskRole, PremiseStatus, SlotState, calendar_diff, compare_coverage, make_brief, render_brief,
    review_calendar,
)
from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.desk_fixtures import (
    ARTIST, BY_SOURCE, CASES, GUIDES, MOVED_DATES, NEXT, NEXT_DATES, NOW, PAST, PUBLISHED_R1, RELEASE, REVIEWER, RULES, SCOPE,
    blind_packets, fixture_briefs, monitor_series, seed,
)
from vjsmag.desk_io import json_record, load_proposals, load_slots, main
from vjsmag.desk_monitor import Capture, CaptureStatus, ChangeKind, Conflict, Region, count_groups, replay
from vjsmag.rights import Use

CONTRACT = Path(__file__).resolve().parents[1] / "contracts" / "editorial-desk.schema.json"


@pytest.fixture(scope="module")
def all_briefs():
    return {brief.proposal_id: brief for brief in fixture_briefs()}


@pytest.fixture
def local(tmp_path):
    with DecisionJournal(tmp_path / "private", reviewers={
        REVIEWER: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS}),
    }, clock=lambda: NOW) as journal:
        yield journal, seed(journal)


@pytest.mark.parametrize("case", CASES, ids=lambda item: item.proposal.id)
def test_brief_cases_are_reviewable_proposals(case, all_briefs):
    brief = all_briefs[case.proposal.id]
    premise = brief.premises[0]
    assert brief.status == "proposal_only"
    assert (premise.status, premise.event_timing) == (case.status, case.timing)
    assert brief.angle and brief.questions and brief.review_tasks and brief.proposed_for
    if case.status in {PremiseStatus.QUESTION, PremiseStatus.DISPUTED}:
        assert premise.statement is None
        assert premise.question in brief.questions
        assert brief.missing_sources
        assert case.proposal.premises[0].statement not in render_brief(brief)
    else:
        assert premise.statement is not None and premise.support
        assert all(proof.published_on and proof.citation.locator.anchor for proof in premise.support)
    if case.contra:
        assert case.status is PremiseStatus.DISPUTED
        assert len(premise.contrary) == 1
        assert "Contrary account" in render_brief(brief)


def test_past_and_future_editions_are_distinct(all_briefs):
    past = all_briefs["past-programme"]
    future = all_briefs["future-programme"]
    assert past.target == PAST and future.target == NEXT
    assert "2024-08-20" in render_brief(past)
    assert "2026-09-20" in render_brief(future)
    assert "once this edition takes place" in future.angle
    assert all_briefs["past-dates-for-future-edition"].premises[0].status is PremiseStatus.QUESTION


def test_replay_metrics_reschedule_guide_review_and_rate_limit_retention():
    replayed = monitor_series()
    assert replayed["metrics"] == {
        "expected": 16, "alerts": 16, "true_positive": 16, "precision": 1.0, "recall": 1.0, "missed": 0,
    }
    original, copies, updated = replayed["reports"]
    assert {lead["target"]["topic"] for lead in original["leads"]} == {
        "artist", "technical_breakthrough", "festival", "software_release", "creative_coding_movement", "av_exhibition", "research",
    }
    assert original["leads"] and not copies["leads"]
    assert copies["excluded"] == 1
    assert any(change["kind"] == ChangeKind.RATE_LIMITED for change in copies["changes"])
    assert any(item["source"] == "feed" and item["status"] is CaptureStatus.AVAILABLE for item in copies["active"])
    moved = next(change for change in updated["changes"] if change["kind"] == ChangeKind.RESCHEDULED)
    assert moved["before"]["dates"] == asdict(NEXT_DATES)
    assert moved["after"]["dates"] == asdict(MOVED_DATES)
    assert not any(lead["target"]["edition"] == "2024" for lead in updated["leads"])
    release = next(change for change in updated["changes"] if change["source"] == "release-notes")
    assert release["guides_for_review"] == ("fixture-layer-guide",)
    assert not any(item["source"] == "artist" for item in updated["active"])
    assert any(item["source"] == "artist" and item["status"] is CaptureStatus.WITHDRAWN for item in updated["history"])


def test_duplicate_documents_origins_and_translations_count_once():
    origin = BY_SOURCE["press-office"]
    daughter = replace(origin, source="press-copy", url="https://press-copy.example.invalid/feed",
                       derived_from=origin.source)
    translation = replace(daughter, source="press-translation", url="https://press-translation.example.invalid/feed",
                          sha256="e" * 64, locale="pt")
    report = replay((), (translation, daughter, origin), RULES, now=NOW)
    assert len(report.leads) == 1
    lead = report.leads[0]
    assert lead.document_groups == 1
    assert len(lead.sources) == 3 and Conflict.SPONSORSHIP in lead.conflicts
    from_derivative = replay((), (translation,), RULES, now=NOW)
    assert from_derivative.leads[0].conflicts == (Conflict.SPONSORSHIP,)
    assert count_groups((("origin:x", "digest:a"), ("origin:y", "digest:b"), ("digest:a", "origin:y"))) == 1


def test_allowlist_and_revision_replay_fail_closed():
    release = BY_SOURCE["release-notes"]
    wrong_host = replace(release, url="https://release-notes.example.invalid.evil.example.invalid/feed")
    wrong_path = replace(release, url=release.url + "/other")
    for row in (wrong_host, wrong_path):
        result = replay((), (row,), RULES, now=NOW)
        assert not result.active and result.excluded == 1
    with pytest.raises(ValueError, match="duplicate|invalid_desk_allowlist"):
        replay((), (release,), (*RULES, RULES[0]), now=NOW)
    with pytest.raises(ValueError, match="one_observation_per_source"):
        replay((), (release, release), RULES, now=NOW)
    later = NOW + timedelta(days=1)
    first = replay((), (release,), RULES, now=NOW)
    updated_observation = replace(release, observed_at=later)
    assert not replay(first.history, (updated_observation,), RULES, now=later).changes
    with pytest.raises(ValueError, match="source_revision_reused"):
        replay(first.history, (replace(updated_observation, sha256="a" * 64),), RULES, now=later)
    with pytest.raises(ValueError, match="clock_or_order"):
        replay(first.history, (release,), RULES, now=later)
    next_revision = replace(updated_observation, revision="r2", sha256="9" * 64)
    update = replay(first.history, (next_revision,), RULES, now=later, guides=GUIDES)
    assert update.changes[0].kind is ChangeKind.REVISED
    assert update.changes[0].guides_for_review == ("fixture-layer-guide",)
    later += timedelta(days=1)
    with pytest.raises(ValueError, match="revision_rollback"):
        replay(update.history, (replace(release, observed_at=later),), RULES, now=later)
    with pytest.raises(ValueError, match="item_key_reused"):
        wrong_target = replace(release.items[0], target=replace(RELEASE, version="9.9.9"))
        replay(first.history, (replace(next_revision, items=(wrong_target,)),), RULES, now=later)
    with pytest.raises(ValueError, match="postdate_capture"):
        replace(release, published_on=later.date())


def test_exact_premise_rights_and_source_withdrawal_are_rechecked(local):
    journal, requests = local
    case = CASES[0]
    report = replay((), PUBLISHED_R1, RULES, now=NOW)
    assert make_brief(case.proposal, report, RULES, journal, SCOPE, requests, on=NOW.date()).premises[0].status is PremiseStatus.FACT
    changed = replace(case.proposal, premises=(replace(case.proposal.premises[0], statement="An invented stronger assertion."),))
    forged = make_brief(changed, report, RULES, journal, SCOPE, requests, on=NOW.date())
    assert forged.premises[0].status is PremiseStatus.QUESTION
    assert "invented stronger" not in render_brief(forged)
    no_access = make_brief(case.proposal, report, RULES, journal, replace(SCOPE, platform="another-desk"), requests, on=NOW.date())
    assert no_access.premises[0].status is PremiseStatus.QUESTION and no_access.premises[0].support == ()
    with pytest.raises(ValueError, match="private_view"):
        make_brief(case.proposal, report, RULES, journal, replace(SCOPE, use=Use.INDEX), requests, on=NOW.date())
    key = BY_SOURCE["release-notes"].key
    assert key is not None
    journal.withdraw_source(key, reviewer=REVIEWER, reason="Fictional source correction.")
    refreshed = make_brief(case.proposal, report, RULES, journal, SCOPE, requests, on=NOW.date())
    assert refreshed.premises[0].status is PremiseStatus.QUESTION
    assert refreshed.premises[0].support == ()


def test_unreviewed_capture_digest_date_and_locale_cannot_promote_evidence(local):
    journal, requests = local
    proposal = CASES[0].proposal
    primary = BY_SOURCE["release-notes"]
    for capture in (replace(primary, sha256="0" * 64), replace(primary, published_on=NOW.date() - timedelta(days=1)),
                    replace(primary, locale="pt")):
        report = replay((), (capture,), RULES, now=NOW)
        assert make_brief(proposal, report, RULES, journal, SCOPE, requests, on=NOW.date()).premises[0].status is PremiseStatus.QUESTION
    later = NOW + timedelta(days=1)
    report = replay((primary,), (Capture(primary.source, primary.url, later, CaptureStatus.WITHDRAWN),), RULES, now=later)
    assert make_brief(proposal, report, RULES, journal, SCOPE, requests, on=later.date()).premises[0].support == ()


def test_commissioning_rank_ignores_sponsors_and_deduplicates_pitch_targets():
    release, artist = CASES[0].proposal, CASES[4].proposal
    similar = replace(artist, id="duplicate-proposal")
    sponsored = replace(artist, conflicts=(Conflict.SPONSORSHIP, Conflict.EQUIPMENT_LOAN))
    now = NOW.date()
    earlier = (
        CoverageItem(RELEASE, Region.EUROPE, DeskRole.TECHNICAL_REVIEWER, artist.skill, now),
        CoverageItem(ARTIST, Region.AFRICA, DeskRole.INTERVIEWER, artist.skill, date(2024, 8, 1)),
    )
    coverage, ranked = compare_coverage((release, artist, similar), earlier, on=now)
    assert Region.AFRICA in coverage.uncovered_regions and Region.EUROPE not in coverage.uncovered_regions
    assert coverage.recent_items == 1
    assert len(ranked) == 2 and ranked[0].target == ARTIST
    assert ranked[0].proposals == ("biography-corroborated", "duplicate-proposal")
    assert compare_coverage((release, sponsored, similar), earlier, on=now) == (coverage, ranked)


def test_calendar_only_accepts_current_proposal_or_reserve():
    proposal = CASES[0].proposal
    slot = CalendarSlot("release-slot", proposal.id, proposal.digest, date(2026, 8, 25), SlotState.RESERVE,
                        DeskRole.TECHNICAL_REVIEWER)
    after = replace(slot, proposed_for=date(2026, 9, 2), state=SlotState.PROPOSED)
    assert review_calendar((proposal,), (after,)) == (after,)
    change, = calendar_diff((slot,), (after,))
    assert change.kind == "proposed_change" and change.before == slot and change.after == after
    with pytest.raises(ValueError, match="proposal_or_reserve"):
        replace(after, state="published")
    with pytest.raises(ValueError, match="proposal_binding"):
        review_calendar((replace(proposal, revision="r2"),), (after,))
    with pytest.raises(ValueError, match="proposal_binding"):
        review_calendar((proposal,), (replace(after, contributor_role=DeskRole.CRITIC),))


def test_json_schema_and_one_shot_manual_diff(tmp_path, capsys):
    schema = json.loads(CONTRACT.read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())

    def packet(name, rows):
        path = tmp_path / f"{name}.json"
        data = json_record({"schema_version": 1, name: [asdict(row) for row in rows]})
        assert validator.is_valid(json.loads(data))
        path.write_text(data)
        return path

    allow = packet("sources", RULES)
    captures = packet("captures", PUBLISHED_R1)
    guides = packet("guides", GUIDES)
    proposal = CASES[0].proposal
    proposals = packet("proposals", (proposal,))
    slot = CalendarSlot("fixture", proposal.id, proposal.digest, NOW.date(), SlotState.PROPOSED, DeskRole.TECHNICAL_REVIEWER)
    slots = packet("slots", (slot,))
    assert load_proposals(proposals) == (proposal,)
    assert load_slots(slots) == (slot,)
    cli = ["--allowlist", str(allow), "--input", str(captures), "--guides", str(guides)]
    assert main([*cli, "--as-of", NOW.isoformat()]) == 0
    before = tmp_path / "retained-report.json"
    before.write_text(capsys.readouterr().out)
    later = NOW + timedelta(days=1)
    cap = replace(BY_SOURCE["festival"], observed_at=later)
    # A new read with an unchanged item set leaves the queue empty.
    packet("captures", (cap,))
    assert main([*cli, "--previous", str(before), "--as-of", later.isoformat()]) == 0
    assert json.loads(capsys.readouterr().out)["leads"] == []
    captures.write_text('{"schema_version":1,"captures":[],"captures":[]}')
    with pytest.raises(SystemExit) as failure:
        main([*cli, "--as-of", NOW.isoformat()])
    assert failure.value.code == 2
    assert capsys.readouterr().err == "desk_replay_input_invalid\n"
    invalid_slot = json.loads(json_record({"schema_version": 1, "slots": [{**asdict(slot), "state": "published"}]}))
    assert not validator.is_valid(invalid_slot)


def test_blind_packets_omit_oracle_and_contain_synthetic_source_cards():
    pack = blind_packets()
    assert len(pack["packets"]) == 20
    assert {item["id"] for item in pack["packets"]} == {f"case-{i:02d}" for i in range(1, 21)}
    assert all(set(item) == {"id", "brief", "source_cards"} for item in pack["packets"])
    assert any(item["source_cards"] for item in pack["packets"])
    assert '"matched":' not in json_record(pack)
