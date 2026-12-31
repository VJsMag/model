from dataclasses import asdict, replace
from datetime import timedelta
import json

import pytest

from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.evidence import stable_id
from vjsmag.feedback_benchmark import NOW, REVIEWERS, SAMPLES, SCOPE, admit, cases, corrections, demonstrate, key
from vjsmag.feedback_memory import FeedbackMemory
from vjsmag.feedback_runner import local_retrieval, replay, run
from vjsmag.feedback_types import Domain, Kind, Observation, ObservationKind, Origin, Rule, Task, Tool, Verdict
from vjsmag.workstation import main
from vjsmag.workstation_files import atomic_write, config, json_private
from vjsmag.workstation_store import initialize


@pytest.fixture
def journal(tmp_path):
    with DecisionJournal(tmp_path / "journal", reviewers=REVIEWERS, clock=lambda: NOW) as journal:
        yield journal


def actors(journal):
    return FeedbackMemory(journal, SCOPE, "fixture-operator"), FeedbackMemory(journal, SCOPE, "fixture-editor")


def accepted(journal, rule):
    author, reviewer = actors(journal)
    proposal = author.propose(rule, Origin.MODEL)
    review = reviewer.review(proposal, Verdict.ACCEPTED, previous=None, reason="Independent fixture review")
    return proposal, review


def outcome(memory, ids, task):
    with memory.views(ids) as (view,), local_retrieval(view) as index:
        return run(view, task, index)


def test_model_proposals_disagreements_and_rejections_cannot_activate(journal):
    author, reviewer = actors(journal)
    route = Rule(Kind.ROUTE, "opaque theme", Domain.HISTORY.value)
    proposal = author.propose(route, Origin.MODEL)
    assert author.propose(route, Origin.MODEL) == proposal
    assert outcome(author, (), Task("opaque theme")).status == "specialist_unresolved"
    with pytest.raises(PermissionError, match="independent_feedback_reviewer_required"):
        author.review(proposal, Verdict.ACCEPTED, previous=None, reason="Attempted self-review")
    denied = reviewer.review(proposal, Verdict.REJECTED, previous=None, reason="Unsupported proposal")
    with pytest.raises(PermissionError, match="outdated_rules"):
        reviewer.snapshot((denied,), parent=None)
    with pytest.raises(ValueError, match="feedback_review_changed"):
        reviewer.review(proposal, Verdict.DISPUTED, previous=None, reason="Stale decision")
    disputed = reviewer.review(proposal, Verdict.DISPUTED, previous=denied, reason="Conflicting notes")
    assert reviewer.status(())["reviews"][0]["verdict"] == "unresolved_disagreement"
    with pytest.raises(PermissionError, match="outdated_rules"):
        reviewer.snapshot((disputed,), parent=None)
    with reviewer.inspect(proposal) as inspected:
        assert inspected["author"] == "fixture-operator" and inspected["origin"] == "model"
        assert inspected["verdict"] == "unresolved_disagreement" and inspected["evidence"] is None
    invented = author.propose(Rule(Kind.CORRECTION, "Genlock profile", stable_id("invented"), "2.4"), Origin.MODEL)
    with pytest.raises(PermissionError, match="current_reviewed_evidence"):
        reviewer.review(invented, Verdict.ACCEPTED, previous=None, reason="Model-provided citation cannot authorize evidence")


def test_reviewer_demotion_and_review_withdrawal_invalidate_old_snapshot(tmp_path):
    folder = tmp_path / "journal"
    with DecisionJournal(folder, reviewers=REVIEWERS, clock=lambda: NOW) as journal:
        author, reviewer = actors(journal)
        proposal, review = accepted(journal, Rule(Kind.ROUTE, "opaque theme", Domain.HISTORY.value))
        snapshot = reviewer.snapshot((review,), parent=None)
        reviewer.activate(snapshot, previous=None, reason="Fixture activation")
        assert outcome(author, (), Task("opaque theme")).domain is Domain.HISTORY
    roles = {**REVIEWERS, "fixture-editor": frozenset({ReviewerRole.RIGHTS})}
    with DecisionJournal(folder, reviewers=roles, clock=lambda: NOW) as journal:
        owner = FeedbackMemory(journal, SCOPE, "fixture-operator")
        assert outcome(owner, (), Task("opaque theme")).status == "outdated_feedback"
    with DecisionJournal(folder, reviewers=REVIEWERS, clock=lambda: NOW) as journal:
        author, reviewer = actors(journal)
        reviewer.review(proposal, Verdict.OUTDATED, previous=review, reason="Obsolete after review")
        assert reviewer.status(())["outdated_rules"] == 1
        assert outcome(author, (), Task("opaque theme")).answer is None


def test_exact_scope_current_rights_and_verified_procedure(journal):
    author, reviewer = actors(journal)
    corrected = admit(journal, SAMPLES[1])
    procedure = admit(journal, SAMPLES[3])
    bad = author.propose(Rule(Kind.PROCEDURE, "genlock profile", corrected, "2.4"), Origin.MODEL)
    with pytest.raises(PermissionError, match="current_reviewed_evidence"):
        reviewer.review(bad, Verdict.ACCEPTED, previous=None, reason="Manufacturer text is insufficient")
    wrong_version = author.propose(Rule(Kind.CORRECTION, "Genlock profile", corrected, "2.40"), Origin.MODEL)
    with pytest.raises(PermissionError, match="current_reviewed_evidence"):
        reviewer.review(wrong_version, Verdict.ACCEPTED, previous=None, reason="Revision mismatch")
    proposal, review = accepted(journal, Rule(Kind.PROCEDURE, "SDI checklist", procedure, "9.0"))
    candidate = reviewer.snapshot((review,), parent=None)
    reviewer.activate(candidate, previous=None, reason="Reviewed procedure fixture")
    assert outcome(author, (procedure,), Task("SDI checklist", "9.0")).tool is Tool.PROCEDURE
    assert outcome(author, (procedure,), Task("SDI checklist", "9-0")).answer is None
    # Similar text does not authorize applying the reviewed procedure to a different request.
    assert outcome(author, (procedure,), Task("SDI-checklist", "9.0")).tool is Tool.LOOKUP
    journal.withdraw_grant("procedure-quote", reviewer="fixture-operator", reason="Synthetic quote withdrawal")
    assert outcome(author, (procedure,), Task("SDI checklist", "9.0")).status == "outdated_feedback"
    with reviewer.inspect(proposal) as inspected:
        assert not inspected["current_backing"] and inspected["evidence"] is None
    other = FeedbackMemory(journal, replace(SCOPE, purpose="another-purpose"), "fixture-editor")
    with pytest.raises(ValueError, match="feedback_record_unavailable"):
        with other.views((procedure,), (candidate,)):
            pass
    assert outcome(other, (procedure,), Task("SDI checklist", "9.0")).answer is None


def test_rollback_cannot_reactivate_revoked_ancestor(journal):
    author, reviewer = actors(journal)
    proof = admit(journal, SAMPLES[1])
    _, review = accepted(journal, Rule(Kind.CORRECTION, "Genlock profile", proof, "2.4"))
    first = reviewer.snapshot((review,), parent=None)
    reviewer.activate(first, previous=None, reason="First reviewed snapshot")
    second = reviewer.snapshot((), parent=first)
    with pytest.raises(ValueError, match="feedback_snapshot_changed"):
        reviewer.activate(second, previous=None, reason="Wrong predecessor")
    reviewer.activate(second, previous=first, reason="Pause use before withdrawal")
    journal.withdraw_source(key("source-corrected-mode"), reviewer="fixture-editor", reason="Source withdrawn")
    with pytest.raises(PermissionError, match="outdated_rules"):
        reviewer.activate(first, previous=second, rollback=True, reason="Wrongly restore revoked knowledge")
    reviewer.activate(None, previous=second, rollback=True, reason="Return to empty feedback")
    assert outcome(author, (proof,), Task("Genlock profile", "2.4")).answer is None


def test_expired_permissions_never_become_replay_evidence(tmp_path):
    root = tmp_path / "journal"
    with DecisionJournal(root, reviewers=REVIEWERS, clock=lambda: NOW) as journal:
        _, reviewer = actors(journal)
        proof = admit(journal, SAMPLES[1])
        _, approval = accepted(journal, Rule(Kind.CORRECTION, "Genlock profile", proof, "2.4"))
        snapshot = reviewer.snapshot((approval,), parent=None)
    with DecisionJournal(root, reviewers=REVIEWERS, clock=lambda: NOW + timedelta(days=2)) as journal:
        author, reviewer = actors(journal)
        with author.views((proof,), (None, snapshot)) as (baseline, staged):
            assert not baseline.evidence and not staged.evidence and not staged.reviewed[0].current
        with pytest.raises(PermissionError, match="outdated_rules"):
            reviewer.activate(snapshot, previous=None, reason="Attempt at expired grant")


def test_conflicting_context_and_incompatible_tool_requests_abstain(journal):
    author, reviewer = actors(journal)
    _, one = accepted(journal, Rule(Kind.ROUTE, "field note", Domain.HISTORY.value))
    _, two = accepted(journal, Rule(Kind.ROUTE, "field note revised", Domain.AV.value))
    _, three = accepted(journal, Rule(Kind.TOOL, "field note", Tool.FRAME_DELAY.value))
    snap = reviewer.snapshot((one, two, three), parent=None)
    reviewer.activate(snap, previous=None, reason="Independent fixture rules")
    assert outcome(author, (), Task("field note revised")).status == "ambiguous_feedback"
    assert outcome(author, (), Task("field note", frames=1, fps_numerator=25, fps_denominator=1)).status == "tool_scope_denied"


def test_replay_metrics_and_regression_reporting(journal, tmp_path):
    report = demonstrate(tmp_path / "demo")
    assert report["total"] == report["metrics"]["after"]["passed"] == 23
    assert report["metrics"]["before"]["passed"] == 5 and report["regressions"] == 0
    assert report["withdrawal_status"] == "outdated_feedback" and report["rollback_excluded_withdrawn_evidence"]
    assert report["recurring_patterns"] == report["knowledge_gaps"] == 1
    assert report["patterns_linked_while_active"] == 1
    author, reviewer = actors(journal)
    ids = {sample.name: admit(journal, sample) for sample in SAMPLES}
    approvals = tuple(accepted(journal, rule)[1] for rule in corrections(ids))
    current = reviewer.snapshot(approvals, parent=None)
    with author.views(tuple(ids.values()), (current, None)) as (before, after):
        backwards = replay(before, after, cases(ids))
    assert backwards["regressions"] == 18 and backwards["improved"] == 0


def test_cli_reads_owner_only_input_and_uses_configured_human_identity(tmp_path, capsys):
    tmp_path.chmod(0o700)
    root = tmp_path / "workstation"
    root.mkdir(mode=0o700)
    settings = {"schema": 1, "profile": "linux-cpu", "operator": "fixture-operator",
                "reviewers": {actor: sorted(role.value for role in roles) for actor, roles in REVIEWERS.items()},
                "purpose": SCOPE.purpose, "territory": SCOPE.territory, "article": None, "status_port": 8765}
    initialize(root, settings)
    base = ["--root", str(root), "feedback"]

    def invoke(command, payload, output=None):
        request = tmp_path / "request.json"
        atomic_write(request, payload, replace=True)
        args = [*base, command, "--request", str(request)]
        if output:
            args += ["--output", str(output)]
        return main(args)

    proposal = {"kind": "route", "trigger": "confidential fixture caption", "value": "journalism",
                "version": None, "origin": "model"}
    assert invoke("propose", {**proposal, "actor": "fixture-editor"}) == 2
    capsys.readouterr()
    assert invoke("propose", proposal) == 0
    response = capsys.readouterr().out
    assert proposal["trigger"] not in response
    id = json.loads(response)["proposal"]
    review = {"proposal": id, "verdict": "accepted", "previous": None, "reason": "Independent fixture review"}
    assert invoke("review", review) == 3
    settings["operator"] = "fixture-editor"
    assert config(settings).operator == "fixture-editor"
    atomic_write(root / "config.json", settings, replace=True)
    assert invoke("inspect", {"proposal": id}, tmp_path / "proposal.json") == 0
    assert json_private(tmp_path / "proposal.json")["rule"]["trigger"] == proposal["trigger"]
    assert invoke("review", review) == 0
    approval = json.loads(capsys.readouterr().out.splitlines()[-1])["review"]
    assert invoke("snapshot", {"reviews": [approval], "parent": None}) == 0
    snapshot = json.loads(capsys.readouterr().out)["snapshot"]
    selection = {"snapshot": snapshot, "previous": None, "reason": "Exercise controlled activation"}
    assert invoke("activate", selection) == 0
    task = asdict(Task("confidential fixture caption"))
    assert invoke("run", task, tmp_path / "routed.json") == 4
    outcome = json_private(tmp_path / "routed.json")["outcome"]
    assert outcome["domain"] == "journalism" and outcome["status"] == "missing_evidence"
    fixture = {"id": "specialist", "task": task, "status": "missing_evidence", "domain": "journalism",
               "tool": "lookup", "binding": None, "answer_digest": None}
    assert invoke("replay", {"before": None, "after": snapshot, "cases": [fixture]}, tmp_path / "replay.json") == 0
    assert json_private(tmp_path / "replay.json")["improved"] == 1
    assert invoke("rollback", {**selection, "snapshot": None, "previous": snapshot}) == 0
    assert invoke("run", task, tmp_path / "baseline.json") == 4
    assert json_private(tmp_path / "baseline.json")["outcome"]["status"] == "specialist_unresolved"
    for i in range(3):
        event = Observation(stable_id("event", str(i)), stable_id("case", str(i % 2)), "caption-style", ObservationKind.ERROR)
        assert invoke("observe", asdict(event)) == 0
    assert main([*base, "status", "--output", str(tmp_path / "status.json")]) == 0
    assert json_private(tmp_path / "status.json")["issues"][0]["distinct_cases"] == 2
    assert "caption-style" not in capsys.readouterr().out


def test_workstation_rechecks_rights_after_candidate_preparation(tmp_path, monkeypatch):
    from vjsmag import feedback_workstation

    tmp_path.chmod(0o700)
    root = tmp_path / "workstation"
    root.mkdir(mode=0o700)
    settings = {"schema": 1, "profile": "linux-cpu", "operator": "fixture-operator",
                "reviewers": {actor: sorted(role.value for role in roles) for actor, roles in REVIEWERS.items()},
                "purpose": SCOPE.purpose, "territory": SCOPE.territory, "article": None, "status_port": 8765}
    initialize(root, settings)
    path = root / "journal"
    with DecisionJournal(path, reviewers=REVIEWERS, clock=lambda: NOW) as journal:
        binding = admit(journal, SAMPLES[-1])
    atomic_write(root / "catalog.json", [binding], replace=True)

    def opened(root, reviewers):
        return DecisionJournal(root, reviewers=reviewers, clock=lambda: NOW)

    def compute_then_withdraw(view, task, index):
        result = run(view, task, index)
        assert result.binding == binding
        with DecisionJournal(path, reviewers=REVIEWERS, clock=lambda: NOW) as journal:
            journal.withdraw_source(key("source-normal-ndi"), reviewer="fixture-editor", reason="Withdraw during preparation")
        return result

    monkeypatch.setattr(feedback_workstation, "DecisionJournal", opened)
    monkeypatch.setattr(feedback_workstation, "run", compute_then_withdraw)
    request = tmp_path / "task.json"
    output = tmp_path / "answer.json"
    atomic_write(request, asdict(Task("NDI bridge")))
    assert main(["--root", str(root), "feedback", "run", "--request", str(request), "--output", str(output)]) == 4
    assert not output.exists()
