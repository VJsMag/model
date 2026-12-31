from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Event
from time import monotonic
import json

import pytest

from vjsmag.expert_fixtures import NOW, evidence, open_fixture, seed
from vjsmag.expert_local import LoopbackSelector, ModelApproval, fact_commitment
from vjsmag.expert_router import Limits, Router
from vjsmag.expert_routing import Domain, Family, Intent, Request, plan
from vjsmag.local_runtime import LocalRoute


@pytest.fixture
def journal(tmp_path: Path):
    with open_fixture(tmp_path) as store:
        yield store


def test_hierarchy_and_cross_domain_decomposition():
    route = plan(Request("Diagnose the NDI feed and then plan the proxy edit conform."))
    assert [task.family for task in route.tasks] == [Family.LIVE, Family.CREATIVE]
    assert [task.domain for task in route.tasks] == [Domain.AV, Domain.FILM]
    assert [task.intent for task in route.tasks] == [Intent.DIAGNOSE, Intent.PLAN]
    assert plan(Request("Verify the WGSL shader compute dispatch.")).tasks[0].intent is Intent.VERIFY
    assert plan(Request("Verify lens shift and pixel density.")).tasks[0].domain is Domain.PROJECTION
    assert plan(Request("Visual music projection mapping")).reason == "unqualified_or_ambiguous"
    assert plan(Request("Genlock; clip layer; shader"), maximum=2).reason == "decomposition_limit"


def test_retrieval_scope_conflicts_and_budget(journal):
    router = Router(seed(journal))
    source = evidence(journal)
    result = router.respond(Request("Check the NDI feed receiver; Verify lens shift and pixel density."), source)
    assert result.status == "candidate"
    assert [fact.subject for section in result.sections for fact in section.facts] == ["ndi", "shift"]
    assert all(fact.citations for section in result.sections for fact in section.facts)
    cases = (
        ("Explain bridgehandoff cue handoff.", None, "expert_disagreement"),
        ("Verify vaultonly archival chronology.", None, "insufficient_evidence"),
        ("Estimate the artist credit.", None, "specialist_unqualified"),
        ("Verify the beat grid tempo.", "9.0", "insufficient_evidence"),
        ("Verify the beat grid tempo; tell me about gardening.", None, "unqualified_or_ambiguous"),
    )
    for query, version, reason in cases:
        denied = router.respond(Request(query, version), source)
        assert denied.status == "abstain" and denied.reason == reason and not denied.sections
    small = replace(router, limits=Limits(max_answer_bytes=16))
    assert small.respond(Request("Check the NDI feed receiver."), source).reason == "execution_limit"


def test_withdrawal_during_selection_clears_entire_answer(journal):
    router = Router(seed(journal))
    source = evidence(journal)
    query = Request("Verify HDMI refresh rate and NDI feed receiver; Verify lens shift projector and homography control points.")

    class Withdraw:
        def choose(self, _domain, _intent, facts, _deadline):
            journal.withdraw_source(facts[0].citations[0].source, reviewer="fixture-reviewer", reason="Synthetic retraction")
            return (facts[0].subject,)

    assert router.respond(query, source).status == "candidate"
    result = router.respond(query, source, selector=Withdraw())
    assert result.status == "abstain" and result.reason == "evidence_changed" and not result.sections


def test_single_loopback_model_uses_only_approved_data(journal):
    router = Router(seed(journal))
    source = evidence(journal)
    query = Request("Verify HDMI refresh rate and NDI feed receiver; Verify lens shift projector and homography control points marker-zeta.")
    before = router.respond(query, source)
    facts = tuple(fact for section in before.sections for fact in section.facts)
    calls = []

    def fixture(route, payload):
        calls.append((route.port, route.model))
        assert "marker-zeta" not in json.dumps(payload)
        assert "urn:synthetic:" not in json.dumps(payload)
        return {"model": route.model, "choices": [{"message": {"content": '{"ids":[1]}'}}]}

    route = LocalRoute(8764, "fixture-shared", True)
    approved = ModelApproval(frozenset(fact_commitment(item) for item in facts), NOW + timedelta(days=1))
    selector = LoopbackSelector(route, approved, transport=fixture, clock=lambda: NOW)
    result = router.respond(query, source, selector=selector)
    assert result.model_selections == 2 and calls == [(8764, "fixture-shared")] * 2
    assert [section.facts for section in result.sections] == [tuple(reversed(section.facts)) for section in before.sections]

    incomplete = ModelApproval(frozenset(fact_commitment(item) for item in before.sections[0].facts), approved.expires)
    calls.clear()
    selector = LoopbackSelector(route, incomplete, transport=fixture, clock=lambda: NOW)
    assert router.respond(query, source, selector=selector).model_selections == 1
    assert len(calls) == 1
    calls.clear()
    selector = LoopbackSelector(route, approved, transport=fixture, clock=lambda: NOW + timedelta(days=1))
    assert router.respond(query, source, selector=selector).model_selections == 0
    assert calls == []


@pytest.mark.parametrize("reply", ['{"ids":[99]}', '{"ids":[true]}', '{"ids":[0],"statement":"forged"}'])
def test_forged_model_reply_is_discarded(journal, reply):
    router = Router(seed(journal))
    source = evidence(journal)
    request = Request("Verify HDMI refresh rate and NDI feed receiver.")
    expected = router.respond(request, source)
    approved = ModelApproval(frozenset(fact_commitment(item) for item in expected.sections[0].facts), NOW + timedelta(days=1))
    selector = LoopbackSelector(LocalRoute(8764, "fixture-shared", True), approved, clock=lambda: NOW,
                                transport=lambda route, _payload: {"model": route.model,
                                                                   "choices": [{"message": {"content": reply}}]})
    assert router.respond(request, source, selector=selector) == expected
    conflict = router.respond(Request("Explain bridgehandoff cue handoff."), source, selector=selector)
    assert conflict.reason == "expert_disagreement"


def test_model_timeout_bounds_wait_and_prevents_parallel_dispatch(journal):
    router = Router(seed(journal))
    source = evidence(journal)
    response = router.respond(Request("Check the NDI feed receiver."), source)
    facts = response.sections[0].facts
    entered = Event()
    release = Event()
    completed = Event()
    calls = []

    def block(_route, _payload):
        calls.append(True)
        entered.set()
        try:
            release.wait(3)
            return {}
        finally:
            completed.set()

    approval = ModelApproval(frozenset({fact_commitment(facts[0])}), NOW + timedelta(days=1))
    selector = LoopbackSelector(LocalRoute(8764, "fixture", True), approval, transport=block, clock=lambda: NOW)
    try:
        start = monotonic()
        assert selector.choose(Domain.AV, Intent.VERIFY, facts, start + .15) == ()
        assert entered.is_set() and monotonic() - start < 1
        assert selector.choose(Domain.AV, Intent.VERIFY, facts, monotonic() + 1) == ()
        assert len(calls) == 1
    finally:
        release.set()
        assert completed.wait(1)


def test_cli_uses_private_workstation_state_and_writes_only_review_candidates(tmp_path, capsys):
    from dataclasses import asdict

    from vjsmag.experts import main
    from vjsmag.workstation_files import atomic_write, json_private

    root = tmp_path / "workstation"
    root.mkdir(mode=0o700)
    reviewer = "fixture-reviewer"
    atomic_write(root / "config.json", {"schema": 1, "profile": "linux-cpu", "operator": reviewer,
                                       "reviewers": {reviewer: ["evidence", "rights"]}, "purpose": "expert-fixture",
                                       "territory": "CA", "article": None, "status_port": 8765})
    # Use grants with a valid term on the CLI clock.
    from datetime import datetime, timezone
    from unittest.mock import patch
    from vjsmag.decision_journal import DecisionJournal
    from vjsmag.expert_fixtures import ROSTER

    with DecisionJournal(root / "journal", reviewers=ROSTER, clock=lambda: datetime.now(timezone.utc)) as j:
        with patch("vjsmag.expert_fixtures.NOW", datetime.now(timezone.utc) - timedelta(seconds=5)):
            entries = seed(j)
    atomic_write(root / "catalog.json", [entry.binding_id for entry in entries])
    rows = [{**asdict(entry), "intents": sorted(entry.intents)} for entry in entries]
    registry = tmp_path / "registry.json"
    atomic_write(registry, rows)
    query = tmp_path / "query.txt"
    query.write_text("Check the NDI feed receiver.")
    query.chmod(0o600)
    output = tmp_path / "answer.json"
    args = ["--root", str(root), "--registry", str(registry), "--query-file", str(query), "--output", str(output)]
    assert main(args) == 0
    assert json_private(output)["status"] == "candidate"
    assert "receiver" not in capsys.readouterr().out
    assert output.stat().st_mode & 0o077 == 0
