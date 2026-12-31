"""Synthetic show paperwork, incident safety and recovery boundaries."""

from dataclasses import asdict, replace
from fractions import Fraction
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from vjsmag.av_incidents import FallbackKind, Probe, Sample, SampleOrigin, Stop, diagnose
from vjsmag.av_operations import BuildPin, Phase, Role, Specialist, bind_patches
from vjsmag.av_operations_fixtures import BASELINE, BUILDS, CASES, FIX, GRAPH, PLAN, run
from vjsmag.av_recovery import Recovery, attest_fix, prepare_handoff, simulate
from vjsmag.signal_fixtures import VIDEO_PAIR
from vjsmag.signal_types import Direction
from vjsmag.signals import SignalGraph

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
BY_ID = {case.id: case for case in CASES}


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_incident_evaluation(case):
    resolution = run(case)
    report = resolution.report
    assert (report.stop, report.fallback.kind, resolution.status) == (case.stop, case.fallback, case.recovery)
    assert tuple(hypothesis.code for hypothesis in report.hypotheses) == case.hypotheses
    assert resolution.verifier is None
    assert report.stop_condition and report.fallback.action and report.fallback.checkpoint
    assert [step.priority for step in report.sequence] == list(range(1, len(report.sequence) + 1))
    assert report.sequence and all(step.checkpoint for step in report.sequence)
    assert all(sample in report.observations for hypothesis in report.hypotheses for sample in hypothesis.observations)
    if case.incident.hazards:
        assert report.referrals and report.stop is Stop.SPECIALIST
        assert report.fallback.kind is FallbackKind.HOLD


def test_plan_bindings_cue_schedule_and_accessibility():
    assert len(BY_ID) >= 20
    assert bind_patches(PLAN, GRAPH) == BASELINE.bindings
    assert {task.phase for task in PLAN.tasks} == set(Phase)
    assert all(task.stop_if and task.checkpoint for task in PLAN.tasks)
    assert PLAN.tasks[1].specialist is Specialist.ELECTRICAL
    assert PLAN.power_handoff().known_nameplate_watts == 520
    assert PLAN.power_handoff().complete_inventory_watts is None
    assert PLAN.power_handoff().referral is Specialist.ELECTRICAL
    assert "standby-source" in PLAN.power_handoff().unknown_devices
    with pytest.raises(ValueError, match="cue_outside_scheduled_io"):
        replace(PLAN, cues=(*PLAN.cues[:-1], replace(PLAN.cues[-1], at_ms=60_000)))
    with pytest.raises(ValueError, match="cue.*chronological"):
        replace(PLAN, cues=tuple(reversed(PLAN.cues)))
    with pytest.raises(ValueError, match="operations_standby_accessibility_gap"):
        bind_patches(replace(PLAN, io=(PLAN.io[0], replace(PLAN.io[1], accessibility=()), PLAN.io[2])), GRAPH)
    with pytest.raises(ValueError, match="dependency"):
        replace(PLAN, tasks=(PLAN.tasks[1], PLAN.tasks[0], *PLAN.tasks[2:]))
    with pytest.raises(ValueError, match="endpoint_mismatch"):
        bind_patches(replace(PLAN, io=(replace(PLAN.io[0], source_port="standby-out"), *PLAN.io[1:])), GRAPH)


def test_graph_rejects_bad_directions_and_baseline_requires_exact_firmware():
    bad = SignalGraph(VIDEO_PAIR.devices, (VIDEO_PAIR.ports[0], replace(VIDEO_PAIR.ports[1], direction=Direction.OUT)),
                      VIDEO_PAIR.hops)
    with pytest.raises(ValueError, match="wrong_direction"):
        bad.path_ports(("wire",))
    with pytest.raises(ValueError, match="operations_firmware_baseline_incomplete"):
        bind_patches(replace(PLAN, builds=BUILDS[1:]), GRAPH)
    with pytest.raises(ValueError, match="specific_operations_version"):
        BuildPin("server", "firmware", "latest")
    case = BY_ID["server-bus-wrong"]
    changed = replace(BASELINE, bindings=BASELINE.bindings[:-1])
    report = diagnose(changed, GRAPH, case.builds, case.incident, case.observations, now_ms=case.now_ms)
    assert report.stop is Stop.BASELINE
    assert report.hypotheses == ()


def test_bad_probes_fail_closed_and_preserve_scope():
    case = BY_ID["server-bus-wrong"]
    sample = case.observations[0]
    with pytest.raises(ValueError, match="probe_value"):
        replace(sample, probe=Probe.OUTPUT_REFRESH_HZ, value=60)
    with pytest.raises(ValueError, match="aligned_window"):
        replace(sample, probe=Probe.RECEIVER_LOSS, value=1)
    with pytest.raises(ValueError, match="probe_value"):
        replace(sample, probe=Probe.HDMI_ERRORS, value=True)
    assert replace(sample, probe=Probe.OUTPUT_REFRESH_HZ, value=Fraction(60_000, 1001)).value == Fraction(60_000, 1001)
    suspect = replace(sample, patch="ndi")
    report = diagnose(BASELINE, GRAPH, BUILDS, case.incident, (sample, suspect), now_ms=case.now_ms)
    assert report.stop is Stop.TELEMETRY
    assert report.observations == (sample,)
    assert report.notices == ("Excluded 1 out-of-scope observations.",)
    future = replace(sample, at_ms=case.now_ms + 1)
    assert diagnose(BASELINE, GRAPH, BUILDS, case.incident, (future,), now_ms=case.now_ms).stop is Stop.TELEMETRY
    with pytest.raises(ValueError, match="observation_batch"):
        diagnose(BASELINE, GRAPH, BUILDS, case.incident, (sample for _ in range(257)), now_ms=case.now_ms)


def test_stale_plan_software_and_past_deadline_do_not_recommend_takeover():
    case = BY_ID["redundancy-ready-for-review"]
    old_paperwork_id = replace(case.incident, baseline_digest="a" * 64)
    assert diagnose(BASELINE, GRAPH, BUILDS, old_paperwork_id, case.observations, now_ms=case.now_ms).stop is Stop.BASELINE
    timed = replace(case.incident, deadline_ms=case.now_ms)
    report = diagnose(BASELINE, GRAPH, BUILDS, timed, case.observations, now_ms=case.now_ms)
    assert report.stop is Stop.DEADLINE
    assert report.fallback.kind is FallbackKind.HOLD
    handoff = prepare_handoff(report, Role.VIDEO, Role.SHOW_CALLER)
    assert (handoff.stop, handoff.incident_id, handoff.baseline_digest) == (Stop.DEADLINE, case.id, BASELINE.digest)


def test_standby_must_also_be_in_current_schedule():
    primary, standby, guest = PLAN.io
    delayed = BASELINE.capture(replace(PLAN, io=(primary, replace(standby, available_from_ms=18_000), guest)), GRAPH)
    case = BY_ID["redundancy-ready-for-review"]
    incident = replace(case.incident, baseline_digest=delayed.digest)
    report = diagnose(delayed, GRAPH, BUILDS, incident, case.observations, now_ms=case.now_ms)
    assert report.stop is Stop.REDUNDANCY
    assert report.fallback.kind is FallbackKind.HOLD


def test_synthetic_and_operator_resolution_paths_are_distinct():
    case = BY_ID["server-recovery-off-air"]
    human_samples = tuple(replace(item, origin=SampleOrigin.OPERATOR) for item in case.observations)
    assert run(case).status is Recovery.SIMULATED_RECOVERY
    assert simulate(BASELINE, GRAPH, BUILDS, case.incident, human_samples, now_ms=case.now_ms,
                    attempt=FIX).status is Recovery.OPEN
    options = dict(now_ms=case.now_ms, attempt=FIX, authenticated_operator="fixture-operator",
                   authorized_operators=frozenset({"fixture-operator"}))
    assert attest_fix(BASELINE, GRAPH, BUILDS, case.incident, case.observations,
                      **options).reason == "operator_observations_required"
    with pytest.raises(PermissionError, match="authorized_av_operator"):
        attest_fix(BASELINE, GRAPH, BUILDS, case.incident, human_samples, **{
            **options, "authenticated_operator": "self-declared",
        })
    reviewed = attest_fix(BASELINE, GRAPH, BUILDS, case.incident, human_samples, **options)
    assert reviewed.status is Recovery.OPERATOR_VERIFIED_FIX
    assert reviewed.verifier == "fixture-operator"
    assert attest_fix(BASELINE, GRAPH, BUILDS, case.incident, human_samples[1:],
                      **options).reason == "missing_before_observation"
    mixed = (case.observations[0], *human_samples[1:])
    assert diagnose(BASELINE, GRAPH, BUILDS, case.incident, mixed, now_ms=case.now_ms).stop is Stop.TELEMETRY
    hazard = BY_ID["mains-distress"].incident.hazards
    assert attest_fix(BASELINE, GRAPH, BUILDS, replace(case.incident, hazards=hazard), human_samples,
                      **options).status is Recovery.OPEN


def test_recovery_requires_no_failing_sample_after_attempt():
    case = BY_ID["server-recovery-off-air"]
    relapse = Sample(case.incident.patch, Probe.OUTPUT_HEALTHY, False, 17_000, "Synthetic monitor / relapse")
    report = simulate(BASELINE, GRAPH, BUILDS, case.incident, (*case.observations, relapse),
                      now_ms=case.now_ms, attempt=FIX)
    assert report.reason == "stable_return_unconfirmed"
    assert report.status is Recovery.OPEN


def test_schemas_accept_fixture_packets_and_reject_bad_observations(capsys):
    from vjsmag.av_operations_fixtures import _encode, main

    assert main(["plan"]) == 0
    payload = json.loads(capsys.readouterr().out)
    plan_schema = json.loads(CONTRACTS.joinpath("av-operations.schema.json").read_text())
    incident_schema = json.loads(CONTRACTS.joinpath("av-incident.schema.json").read_text())
    for schema in (plan_schema, incident_schema):
        Draft202012Validator.check_schema(schema)
    Draft202012Validator(plan_schema).validate(payload)
    validator = Draft202012Validator(incident_schema)
    for case in CASES:
        packet = {
            "schema_version": 1, "incident": asdict(case.incident), "now_ms": case.now_ms,
            "observations": [asdict(item) for item in case.observations],
            "attempt": asdict(case.attempt) if case.attempt else None,
        }
        validator.validate(json.loads(json.dumps(packet, default=_encode)))
    probe = dict(asdict(BY_ID["hdmi-window-errors"].observations[0]))
    bad = dict(packet, observations=[dict(probe, value=True)])
    assert not validator.is_valid(json.loads(json.dumps(bad)))
    bad["observations"] = [dict(probe, window=None)]
    assert not validator.is_valid(json.loads(json.dumps(bad)))
    bad["observations"] = [dict(probe, self_verified=True)]
    assert not validator.is_valid(json.loads(json.dumps(bad)))
