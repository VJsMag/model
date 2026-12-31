"""Reproducible, fictional AV technician plans and incident simulations."""

import argparse
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
import json

from .av_incidents import Baseline, FallbackKind, Hazard, Incident, Probe, Sample, Stop, Symptom, Window
from .av_operations import (
    BuildPin, Cue, IOEntry, Monitor, OperationsPlan, Patch, Phase, PowerEntry, Redundancy, Rider, Role, Specialist,
    WorkflowTask,
)
from .av_recovery import FixAttempt, Recovery, Resolution, simulate
from .lineage import RevisionKey
from .signal_fixtures import NDI_RIG, VIDEO_PAIR, Rig
from .signal_types import Video
from .signals import SignalGraph


def _rig(prefix: str, template: Rig) -> Rig:
    devices = tuple(replace(device, id=f"{prefix}-{device.id}") for device in template.devices)
    ports = tuple(replace(port, id=f"{prefix}-{port.id}", device=f"{prefix}-{port.device}") for port in template.ports)
    hops = tuple(replace(hop, id=f"{prefix}-{hop.id}", source=f"{prefix}-{hop.source}", sink=f"{prefix}-{hop.sink}")
                 for hop in template.hops)
    return replace(template, id=prefix, devices=devices, ports=ports, hops=hops)


_MAIN = _rig("primary", VIDEO_PAIR)
_STANDBY = _rig("standby", VIDEO_PAIR)
_NDI = _rig("ndi", NDI_RIG)
GRAPH = SignalGraph(_MAIN.devices + _STANDBY.devices + _NDI.devices, _MAIN.ports + _STANDBY.ports + _NDI.ports,
                    _MAIN.hops + _STANDBY.hops + _NDI.hops, _NDI.segments)
BUILDS = tuple(BuildPin(device.id, "firmware", device.firmware) for device in _MAIN.devices + _STANDBY.devices + _NDI.devices
               if device.firmware is not None) + (BuildPin("primary-source", "playback-software", "fixture-6.2.14"),)
IO = tuple(IOEntry(f"{patch}-video", patch, f"{patch}-out", f"{patch}-in", Role.VIDEO, 0, 60_000, ("caption-return",))
           for patch in ("primary", "standby", "ndi"))
TASKS = (
    WorkflowTask("venue-handoff", Phase.LOAD_IN, Role.VENUE, "Confirm paths, access windows, contacts and the unloaded staging area.",
                 "Crew receives the current access and venue instructions.", "Stop if access or affected work ownership is unclear."),
    WorkflowTask("electrical-handoff", Phase.LOAD_IN, Role.VENUE,
                 "Give inventory nameplate data and unavailable values to venue electrical staff.",
                 "The named specialist accepts the inventory for separate assessment.", "Hold equipment setup at electrical boundaries.",
                 ("venue-handoff",), Specialist.ELECTRICAL),
    WorkflowTask("patch-check", Phase.SIGNAL_CHECK, Role.VIDEO, "Compare source and destination labels, baseline and confidence returns.",
                 "The declared direction, exact refresh and expected picture agree.", "Hold when a connector, direction or mode differs.",
                 ("venue-handoff",)),
    WorkflowTask("access-check", Phase.REHEARSAL, Role.ACCESSIBILITY, "Review captions and accessible fallback on both scheduled returns.",
                 "The requested access services remain visible and legible during the exercise.", "Hold when an access service is lost.",
                 ("patch-check",)),
    WorkflowTask("standby-check", Phase.REHEARSAL, Role.VIDEO, "Rehearse the standby decision off-air with the show caller.",
                 "End-to-end standby monitors and failure domains are recorded.", "Hold if a dependency or return is unverified.",
                 ("patch-check", "access-check")),
    WorkflowTask("show-monitor", Phase.SHOW, Role.VIDEO, "Watch designated confidence returns and log time-labeled differences.",
                 "The return and cue stay aligned.", "Hold the cue at the caller's stop condition.",
                 ("standby-check",)),
    WorkflowTask("changeover", Phase.CHANGEOVER, Role.SHOW_CALLER, "Confirm the incoming operator, patch ownership and cue timing.",
                 "Both operators acknowledge the incoming route and accessibility checks.", "Hold at the agreed deadline.",
                 ("patch-check", "access-check")),
    WorkflowTask("shift-handoff", Phase.HANDOFF, Role.SHOW_CALLER, "Pass current route revision, open incidents and remaining checks.",
                 "Incoming crew acknowledges ownership and the open stop conditions.", "Hold when there is no receiving owner.",
                 ("venue-handoff",)),
)
PLAN = OperationsPlan(
    RevisionKey("fixture-shows", "synthetic-festival", "r3"),
    Rider("Synthetic festival technician rider",
          ("Use labeled confidence returns.", "Confirm venue access and role handoff with the duty manager."),
          ("Keep the accessible caption return available on standby.",), 18_000),
    BUILDS,
    (Patch("primary", ("primary-wire",), "main-bus", ("primary-path", "primary-render")),
     Patch("standby", ("standby-wire",), "standby-bus", ("standby-path", "standby-render")),
     Patch("ndi", ("ndi-wire",), "guest-bus", ("guest-send", "guest-network"))),
    IO,
    (Cue("first-look", 8000, Phase.REHEARSAL, Role.SHOW_CALLER, ("primary-video",),
         "Call preview check.", "Confirm composition and caption return.", "Hold for missing caption return."),
     Cue("main-look", 12_000, Phase.SHOW, Role.SHOW_CALLER, ("primary-video",),
         "Call the scheduled composition.", "Named confidence return matches the cue.", "Hold for a mismatched output bus."),
     Cue("guest-change", 22_000, Phase.CHANGEOVER, Role.SHOW_CALLER, ("ndi-video", "standby-video"),
         "Call a contained guest handoff.", "Guest and off-air standby returns are visible.", "Hold if standby checks are stale.")),
    TASKS,
    (Monitor("house", "primary", Role.VIDEO, "House image return", "Scheduled image remains present."),
     Monitor("standby-picture", "standby", Role.VIDEO, "Standby end-to-end video return", "Expected output remains active."),
     Monitor("standby-access", "standby", Role.ACCESSIBILITY, "Standby caption return", "Expected captions remain visible."),
     Monitor("guest", "ndi", Role.VIDEO, "Guest confidence return", "The scheduled source is visible.")),
    (Redundancy("primary", "standby", ("standby-picture", "standby-access"), 3000),),
    (PowerEntry("primary-source", 400, "Fixture manufacturer nameplate / power"),
     PowerEntry("primary-sink", 120, "Fixture manufacturer nameplate / rating"),
     PowerEntry("standby-source", None, None)),
)
BASELINE = Baseline.capture(PLAN, GRAPH)
SHARED = Baseline.capture(replace(
    PLAN, revision=replace(PLAN.revision, revision="r4"),
    patches=(PLAN.patches[0], replace(PLAN.patches[1], failure_domains=("primary-path",)), PLAN.patches[2]),
), GRAPH)
ACTUAL_REFRESH = GRAPH.path_ports(PLAN.patches[0].hops)[-1].format
assert isinstance(ACTUAL_REFRESH, Video) and ACTUAL_REFRESH.refresh_hz is not None
SCHEDULED = ACTUAL_REFRESH.refresh_hz


def _read(probe: Probe, value: bool | int | Fraction | str, *, patch: str = "primary", at: int = 12_000,
          start: int | None = None, monitor: str | None = None) -> Sample:
    return Sample(patch, probe, value, at, f"synthetic monitor / {probe} at {at}",
                  None if start is None else Window(start, at), monitor)


def _net(probe: Probe, value: int, *, start: int = 10_000) -> Sample:
    return _read(probe, value, patch="ndi", start=start)


def _standby(at: int = 12_000, *, caption_ok: bool = True) -> tuple[Sample, ...]:
    return (
        _read(Probe.STANDBY_MONITOR, True, patch="standby", at=at, monitor="standby-picture"),
        _read(Probe.STANDBY_MONITOR, caption_ok, patch="standby", at=at, monitor="standby-access"),
    )


@dataclass(frozen=True)
class Case:
    id: str
    incident: Incident
    observations: tuple[Sample, ...]
    stop: Stop
    hypotheses: tuple[str, ...]
    fallback: FallbackKind
    recovery: Recovery
    baseline: Baseline
    now_ms: int
    builds: tuple[BuildPin, ...]
    attempt: FixAttempt | None


def _case(
    id: str, symptom: Symptom, *samples: Sample, patch: str = "primary", stop: Stop = Stop.CALLER,
    clues: tuple[str, ...] = (), standby: bool = False, recovered: bool = False,
    hazard: Hazard | None = None, baseline: Baseline = BASELINE, now: int = 12_000, deadline: int = 28_000,
    builds: tuple[BuildPin, ...] = BUILDS, attempt: FixAttempt | None = None,
) -> Case:
    incident = Incident(id, baseline.digest, symptom, patch, Phase.SHOW, 10_000, deadline,
                        () if hazard is None else (hazard,))
    return Case(id, incident, samples, stop, clues, FallbackKind.STANDBY if standby else FallbackKind.HOLD,
                Recovery.SIMULATED_RECOVERY if recovered else Recovery.OPEN, baseline, now, builds, attempt)


FIX = FixAttempt("Synthetic operator restores the scheduled output in rehearsal.", 13_000, 5000,
                 "Representative playback and confidence checks were scripted in the fictional exercise.")
_BEFORE = _read(Probe.OUTPUT_HEALTHY, False)
_RETURNS = (_read(Probe.OUTPUT_HEALTHY, True, at=14_000), _read(Probe.OUTPUT_HEALTHY, True, at=20_000))

CASES = (
    _case("ndi-source-black", Symptom.MISSING_NDI, _read(Probe.SOURCE_PREVIEW, False, patch="ndi"), patch="ndi",
          clues=("sender_source_unavailable",)),
    _case("ndi-publisher-inactive", Symptom.MISSING_NDI, _read(Probe.SENDER_PUBLISHING, False, patch="ndi"), patch="ndi",
          clues=("publisher_inactive",)),
    _case("ndi-receiver-cannot-discover", Symptom.MISSING_NDI, _read(Probe.RECEIVER_DISCOVERY, False, patch="ndi"), patch="ndi",
          clues=("receiver_discovery_or_scope",)),
    _case("ndi-observation-missing", Symptom.MISSING_NDI, patch="ndi"),
    _case("refresh-source-integer", Symptom.WRONG_REFRESH, _read(Probe.OUTPUT_REFRESH_HZ, Fraction(60)),
          clues=("output_refresh_hz_differs_from_schedule",)),
    _case("refresh-sink-integer", Symptom.WRONG_REFRESH, _read(Probe.SINK_REFRESH_HZ, Fraction(60)),
          clues=("sink_refresh_hz_differs_from_schedule",)),
    _case("refresh-exact-match", Symptom.WRONG_REFRESH, _read(Probe.SINK_REFRESH_HZ, SCHEDULED)),
    _case("refresh-different-at-both-ends", Symptom.WRONG_REFRESH, _read(Probe.SINK_REFRESH_HZ, Fraction(50)),
          _read(Probe.OUTPUT_REFRESH_HZ, Fraction(50)),
          clues=("output_refresh_hz_differs_from_schedule", "sink_refresh_hz_differs_from_schedule")),
    _case("hdmi-sink-unlocks", Symptom.INTERMITTENT_HDMI, _read(Probe.SINK_LOCK, False), clues=("sink_lock_interruption",)),
    _case("hdmi-window-errors", Symptom.INTERMITTENT_HDMI, _read(Probe.HDMI_ERRORS, 4, start=10_000),
          clues=("link_integrity_or_negotiation",)),
    _case("hdmi-upstream-black", Symptom.INTERMITTENT_HDMI, _read(Probe.SOURCE_PREVIEW, False),
          clues=("sender_source_unavailable",)),
    _case("hdmi-fault-not-observed", Symptom.INTERMITTENT_HDMI, _read(Probe.SINK_LOCK, True),
          _read(Probe.HDMI_ERRORS, 0, start=10_000)),
    _case("network-correlated-queue-loss", Symptom.NETWORK_LOSS, _net(Probe.UTILIZATION_PERMILLE, 975),
          _net(Probe.QUEUE_DROPS, 8), _net(Probe.RECEIVER_LOSS, 4), patch="ndi", clues=("directional_congestion_correlated",)),
    _case("network-high-utilization-only", Symptom.NETWORK_LOSS, _net(Probe.UTILIZATION_PERMILLE, 970), patch="ndi",
          clues=("high_load_needs_correlated_counters",)),
    _case("network-different-measurement-windows", Symptom.NETWORK_LOSS, _net(Probe.UTILIZATION_PERMILLE, 975),
          _net(Probe.QUEUE_DROPS, 8), _net(Probe.RECEIVER_LOSS, 4, start=11_000), patch="ndi",
          clues=("high_load_needs_correlated_counters",)),
    _case("network-counters-under-average-threshold", Symptom.NETWORK_LOSS, _net(Probe.UTILIZATION_PERMILLE, 400),
          _net(Probe.QUEUE_DROPS, 8), _net(Probe.RECEIVER_LOSS, 4), patch="ndi", clues=("queue_and_receiver_loss_correlated",)),
    _case("server-bus-wrong", Symptom.WRONG_SERVER_ROUTE, _read(Probe.ROUTED_BUS, "preview-bus"), clues=("unexpected_server_bus",)),
    _case("server-composition-missing", Symptom.WRONG_SERVER_ROUTE, _read(Probe.SOURCE_PREVIEW, False),
          clues=("sender_source_unavailable",)),
    _case("server-recovery-off-air", Symptom.WRONG_SERVER_ROUTE, _BEFORE, *_RETURNS,
          _read(Probe.ROUTED_BUS, "main-bus", at=20_000), recovered=True, now=20_000, attempt=FIX),
    _case("server-return-good-bus-unknown", Symptom.WRONG_SERVER_ROUTE, _BEFORE, *_RETURNS, now=20_000, attempt=FIX),
    _case("refresh-retest-exact", Symptom.WRONG_REFRESH, _BEFORE, *_RETURNS,
          _read(Probe.OUTPUT_REFRESH_HZ, SCHEDULED, at=20_000), _read(Probe.SINK_REFRESH_HZ, SCHEDULED, at=20_000),
          recovered=True, now=20_000, attempt=FIX),
    _case("hdmi-retest-full-window", Symptom.INTERMITTENT_HDMI, _BEFORE, *_RETURNS,
          _read(Probe.SINK_LOCK, True, at=20_000), _read(Probe.HDMI_ERRORS, 0, at=20_000, start=14_000),
          recovered=True, now=20_000, attempt=FIX),
    _case("hdmi-retest-window-too-short", Symptom.INTERMITTENT_HDMI, _BEFORE, *_RETURNS,
          _read(Probe.SINK_LOCK, True, at=20_000), _read(Probe.HDMI_ERRORS, 0, at=20_000, start=17_000),
          now=20_000, attempt=FIX),
    _case("ndi-retest-discovery-and-return", Symptom.MISSING_NDI, replace(_BEFORE, patch="ndi"),
          *(replace(item, patch="ndi") for item in _RETURNS), _read(Probe.SENDER_PUBLISHING, True, patch="ndi", at=20_000),
          _read(Probe.RECEIVER_DISCOVERY, True, patch="ndi", at=20_000), patch="ndi", now=20_000, attempt=FIX, recovered=True),
    _case("network-retest-aligned-loss-counters", Symptom.NETWORK_LOSS, replace(_BEFORE, patch="ndi"),
          *(replace(item, patch="ndi") for item in _RETURNS), _read(Probe.QUEUE_DROPS, 0, patch="ndi", at=20_000, start=14_000),
          _read(Probe.RECEIVER_LOSS, 0, patch="ndi", at=20_000, start=14_000), patch="ndi", now=20_000, attempt=FIX, recovered=True),
    _case("redundancy-retest-independent-return", Symptom.FAILED_REDUNDANCY, _BEFORE, *_RETURNS, *_standby(20_000),
          _read(Probe.FAILOVER_CHECK, True, at=20_000), standby=True, recovered=True, now=20_000, attempt=FIX),
    _case("redundancy-ready-for-review", Symptom.FAILED_REDUNDANCY, _BEFORE, *_standby(), standby=True,
          clues=("primary_confidence_unavailable",)),
    _case("redundancy-stale-monitor", Symptom.FAILED_REDUNDANCY, *_standby(8000), stop=Stop.REDUNDANCY),
    _case("redundancy-captions-missing", Symptom.FAILED_REDUNDANCY, *_standby(caption_ok=False), stop=Stop.REDUNDANCY),
    _case("redundancy-shared-failure-domain", Symptom.FAILED_REDUNDANCY, *_standby(), baseline=SHARED, stop=Stop.REDUNDANCY),
    _case("redundancy-one-monitor-missing", Symptom.FAILED_REDUNDANCY, _standby()[0], stop=Stop.REDUNDANCY),
    _case("ndi-reported-on-hdmi-patch", Symptom.MISSING_NDI, stop=Stop.SYMPTOM_MAPPING),
    _case("expired-diagnostic-window", Symptom.MISSING_NDI, patch="ndi", deadline=12_000, stop=Stop.DEADLINE),
    _case("unreviewed-build-change", Symptom.WRONG_SERVER_ROUTE, stop=Stop.BASELINE,
          builds=BUILDS[:-1] + (replace(BUILDS[-1], version="fixture-6.3.0"),)),
    _case("conflicting-monitor-records", Symptom.INTERMITTENT_HDMI, _read(Probe.SINK_LOCK, True), _read(Probe.SINK_LOCK, False),
          stop=Stop.TELEMETRY),
    _case("mains-distress", Symptom.INTERMITTENT_HDMI, *_standby(), hazard=Hazard.MAINS_DISTRESS, stop=Stop.SPECIALIST),
    _case("structural-movement", Symptom.WRONG_REFRESH, hazard=Hazard.STRUCTURAL_MOVEMENT, stop=Stop.SPECIALIST),
    _case("rigging-movement", Symptom.WRONG_SERVER_ROUTE, hazard=Hazard.RIGGING_MOVEMENT, stop=Stop.SPECIALIST),
    _case("laser-boundary", Symptom.FAILED_REDUNDANCY, hazard=Hazard.LASER_BOUNDARY, stop=Stop.SPECIALIST),
)


def run(case: Case) -> Resolution:
    return simulate(case.baseline, GRAPH, case.builds, case.incident, case.observations,
                    now_ms=case.now_ms, attempt=case.attempt)


def evaluate(cases: tuple[Case, ...] = CASES) -> dict:
    results = []
    for case in cases:
        resolution = run(case)
        report = resolution.report
        checks = (
            report.stop is case.stop,
            tuple(item.code for item in report.hypotheses) == case.hypotheses,
            report.fallback.kind is case.fallback,
            resolution.status is case.recovery and resolution.verifier is None,
            bool(report.sequence) and all(check.checkpoint for check in report.sequence),
            bool(report.stop_condition and report.fallback.checkpoint),
        )
        results.append({"id": case.id, "matched": all(checks), "resolution": asdict(resolution)})
    return {"schema_version": 1, "synthetic": True, "matched": sum(case["matched"] is True for case in results),
            "total": len(results), "cases": results}


def _encode(value: object) -> str:
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError("unknown_fixture_serialization_type")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("material", choices=("plan", "evaluate"))
    args = parser.parse_args(argv)
    if args.material == "plan":
        result = {"schema_version": 1, "synthetic": True, "baseline_digest": BASELINE.digest,
                  "bindings": dict(BASELINE.bindings), "plan": asdict(PLAN), "power_handoff": asdict(PLAN.power_handoff())}
    else:
        result = evaluate()
    print(json.dumps(result, default=_encode, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False))
    return int(args.material == "evaluate" and result["matched"] != result["total"])


if __name__ == "__main__":
    raise SystemExit(main())
