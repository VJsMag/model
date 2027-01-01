from dataclasses import asdict, replace
from fractions import Fraction
import json

import pytest

from vjsmag.digital_twin import ServiceState, Simulator
from vjsmag.led_types import Raster
from vjsmag.signal_budget import LatencyStage, TimingBasis
from vjsmag.signal_types import Connector, Protocol, Transport
from vjsmag.signals import SignalGraph, Verdict
from vjsmag.twin_cli import main, plan, serializable
from vjsmag.twin_fixtures import AS_OF, NAMES, festival, fixture, immersive, mapping, venue
from vjsmag.twin_types import Fault, FaultKind, HopTiming, Route, Scenario, Traffic
from vjsmag.workstation_files import atomic_write, json_private


def simulate(twin, *faults, traffic=(), manual=()):
    return Simulator(twin, on=AS_OF).simulate(Scenario(faults, traffic, manual))


def service(result, name):
    return next(row for row in result.services if row.id == name)


def reasons(item):
    return {entry.code for attempt in item.attempts for entry in attempt.findings}


def changed_port(twin, key, **values):
    return replace(twin, ports=tuple(replace(port, **values) if port.id == key else port for port in twin.ports))


def changed_component(twin, key, **values):
    return replace(twin, components=tuple(replace(item, **values) if item.device.id == key else item for item in twin.components))


@pytest.mark.parametrize(("name", "faults"), zip(NAMES, (7, 12, 10, 9), strict=True))
def test_four_synthetic_twins_are_deterministic_with_reordered_inventories(name, faults):
    twin = fixture(name)
    audit = Simulator(twin, on=AS_OF).audit()
    reordered = replace(twin, components=twin.components[::-1], ports=twin.ports[::-1], hops=twin.hops[::-1],
                        segments=twin.segments[::-1], services=twin.services[::-1])
    assert audit == Simulator(reordered, on=AS_OF).audit()
    assert audit.baseline.origin == "simulation_from_declared_inputs"
    assert not audit.excluded_services and len(audit.single_failures) == faults
    assert all(item.state is ServiceState.PRIMARY for item in audit.baseline.services)
    assert all(hop.verdict is Verdict.SIMULATED for item in audit.baseline.services
               for attempt in item.attempts for hop in attempt.hops)


def test_device_failure_falls_back_automatically_but_shared_clock_and_domain_are_single_points():
    engine = Simulator(festival(), on=AS_OF)
    main_server = Fault(FaultKind.DEVICE, "main-server")
    backup = service(engine.simulate(Scenario((main_server,))), "led-video")
    assert backup.state is ServiceState.ALTERNATE and backup.selected == "alternate"
    assert reasons(backup) == {"simulated_fault"}
    cuts = {cut.fault: cut for cut in engine.audit().single_failures}
    assert not cuts[main_server].lost_services and cuts[main_server].automatic_alternates == ("led-video",)
    assert cuts[Fault(FaultKind.DOMAIN, "stage-feed")].lost_services == ("wall-sync", "led-video")
    assert cuts[Fault(FaultKind.DEVICE, "stage-clock")].lost_services == ("wall-sync", "led-video")
    down = service(engine.simulate(Scenario((main_server, Fault(FaultKind.DEVICE, "spare-server")))), "led-video")
    assert down.state is ServiceState.BLOCKED and len(down.attempts) == 2


def test_transitive_device_dependencies_remain_in_baseline_fault_cone():
    twin = festival()
    twin = changed_component(twin, "main-server", requires=("stage-clock",))
    twin = changed_component(twin, "spare-server", requires=("main-server",))
    result = simulate(twin, Fault(FaultKind.DEVICE, "stage-clock"))
    assert result.disabled_devices == ("main-server", "spare-server", "stage-clock")
    assert result.dependencies.devices["spare-server"] == ("main-server",)
    assert service(result, "led-video").blocking_dependencies == ("wall-sync",)


def test_network_failover_can_exhaust_realistic_shared_capacity_and_recover_with_another_fault():
    twin = immersive()
    west_down = Fault(FaultKind.DEVICE, "west-switch")
    result = simulate(twin, west_down)
    outage = service(result, "exhibition-video")
    assert outage.state is ServiceState.BLOCKED and reasons(outage) == {"simulated_fault", "network_capacity_exceeded"}
    attempted = next(load for load in outage.attempts[-1].loads if load.resource == "segment/east-egress")
    assert (attempted.used, attempted.target) == (195_000_000, 160_000_000)
    assert next(load for load in result.loads if load.resource == attempted.resource).used == 95_000_000
    recovery = simulate(twin, west_down, Fault(FaultKind.HOP, "monitor-feed"))
    assert service(recovery, "exhibition-video").state is ServiceState.ALTERNATE
    assert next(load for load in recovery.loads if load.resource == attempted.resource).used == 110_000_000


def test_unknown_ip_rate_or_background_prevents_assuming_capacity():
    twin = immersive()
    missing = replace(twin, segments=tuple(replace(row, background_wire_bit_s=None)
                                            if row.id == "west-ingress" else row for row in twin.segments))
    result = service(simulate(missing), "exhibition-video")
    assert result.state is ServiceState.BLOCKED and "network_load_unknown" in reasons(result)
    supplied = simulate(missing, traffic=(Traffic("west-ingress", Fraction(10_000_000)),))
    assert service(supplied, "exhibition-video").state is ServiceState.PRIMARY
    rate_gap = replace(twin, hops=tuple(replace(hop, wire_bit_s=None) if hop.id == "west-in" else hop for hop in twin.hops))
    assert "network_load_unknown" in reasons(service(simulate(rate_gap), "exhibition-video"))


def test_switch_fabric_rated_capacity_is_separate_from_link_capacity():
    twin = changed_component(immersive(), "west-switch", fabric_bit_s=Fraction(90_000_000))
    outcome = service(simulate(twin), "exhibition-video")
    assert outcome.state is ServiceState.BLOCKED and "device_capacity_exceeded" in reasons(outcome)
    load = next(load for load in outcome.attempts[0].loads if load.resource == "fabric/west-switch")
    assert (load.used, load.target, load.unit) == (100_000_000, 90_000_000, "bit/s")


def test_reused_logical_hop_reserves_wire_rate_once_and_competing_drivers_are_rejected():
    twin = immersive()
    source = next(item for item in twin.services if item.id == "record-monitor")
    reused = replace(twin, services=twin.services + (replace(source, id="mirror-monitor"),))
    result = simulate(reused)
    assert service(result, "mirror-monitor").state is ServiceState.PRIMARY
    assert next(load for load in result.loads if load.resource == "segment/east-egress").used == 95_000_000
    stage = festival()
    hops = tuple(replace(hop, sink="main-wall-in") if hop.id == "spare-wall" else hop for hop in stage.hops)
    led = next(item for item in stage.services if item.id == "led-video")
    extra = replace(led, id="second-wall-feed", routes=(Route("spare", ("spare-wall",)),), priority=999)
    result = simulate(replace(stage, hops=hops, services=stage.services + (extra,)))
    assert reasons(service(result, "second-wall-feed")) == {"competing_drivers"}


def test_one_physical_output_cannot_implicitly_drive_two_cables():
    stage = festival()
    hops = tuple(replace(hop, source="main-wall-out") if hop.id == "spare-wall" else hop for hop in stage.hops)
    led = next(item for item in stage.services if item.id == "led-video")
    extra = replace(led, id="copy-wall-feed", routes=(Route("copy", ("spare-wall",)),), priority=999)
    result = simulate(replace(stage, hops=hops, services=stage.services + (extra,)))
    assert reasons(service(result, "copy-wall-feed")) == {"physical_fanout_requires_distribution"}


def test_manual_audio_backup_is_an_option_until_switch_is_explicit():
    twin = venue()
    failure = Fault(FaultKind.DEVICE, "main-audio")
    engine = Simulator(twin, on=AS_OF)
    result = service(engine.simulate(Scenario((failure,))), "house-audio")
    assert result.state is ServiceState.MANUAL and result.selected is None and result.switch_candidate == "alternate"
    restored = service(simulate(twin, failure, manual=("house-audio",)), "house-audio")
    assert restored.state is ServiceState.ALTERNATE
    cut = next(cut for cut in engine.audit().single_failures if cut.fault == failure)
    assert cut.manual_options == cut.lost_services == ("house-audio",)
    assert not cut.automatic_alternates
    clock_fault = Fault(FaultKind.HOP, "ptp-clock")
    assert service(simulate(twin, clock_fault), "house-audio").blocking_dependencies == ("audio-clock",)


def test_matching_clock_reference_is_required_and_domain_mismatch_is_detected():
    twin = venue()
    edited = replace(twin, services=tuple(replace(row, requires=()) if row.id == "house-audio" else row
                                          for row in twin.services))
    assert reasons(service(simulate(edited), "house-audio")) == {"clock_dependency_unmodeled"}
    pin = next(port for port in twin.ports if port.id == "main-mix-out")
    assert pin.clock is not None
    clock_conflict = changed_port(twin, pin.id, clock=replace(pin.clock, domain="independent-ptp"))
    result = service(simulate(clock_conflict), "house-audio")
    assert {"clock_domain_mismatch", "clock_dependency_unmodeled"} <= reasons(result)


def test_converter_must_be_present_with_exact_pinned_mode_and_docs_keep_original_authority_rules():
    twin = mapping()
    bridge = "reformat-camera"
    result = simulate(replace(twin, conversions=()))
    assert reasons(service(result, "tracking")) == {"unverified_converter"}
    assert service(result, "left-projection").blocking_dependencies == ("tracking",)
    new_firmware = next(item.device for item in twin.components if item.device.id == "video-converter")
    changed = changed_component(twin, new_firmware.id, device=replace(new_firmware, firmware="updated"))
    assert reasons(service(simulate(changed), "tracking")) == {"unverified_converter"}
    graph = SignalGraph((component.device for component in twin.components), twin.ports, twin.hops)
    assert graph.assess(bridge, on=AS_OF).verdict is Verdict.UNKNOWN
    decision = graph.simulate_hop(bridge, on=AS_OF, conversion_pin=graph.hop_binding(bridge))
    assert decision.verdict is Verdict.SIMULATED and not decision.citations


def test_exact_frame_rate_mismatch_physical_converter_and_unknown_revision_are_reported():
    twin = mapping()
    mode = next(port.format for port in twin.ports if port.id == "left-video-in")
    mismatch = changed_port(twin, "left-video-in", format=replace(mode, fps=Fraction(60)))
    report = service(simulate(mismatch), "left-projection")
    assert reasons(report) == {"frame_rate_mismatch"} and report.attempts[0].hops[0].verdict is Verdict.CONVERTER
    sdi = changed_port(twin, "left-video-in", protocol=Protocol.SDI, transport=Transport.SDI_COAX, connector=Connector.BNC)
    assert reasons(service(simulate(sdi), "left-projection")) == {"protocol_mismatch"}
    unknown = changed_port(twin, "left-video-in", revision=None)
    assert reasons(service(simulate(unknown), "left-projection")) == {"missing_protocol_revision"}


def test_projection_and_led_limits_localize_failures_without_claiming_calibration():
    twin = mapping()
    component = next(item for item in twin.components if item.device.id == "right-projector")
    changed = changed_component(twin, component.device.id, throw=replace(component.throw, distance_m=Fraction(8)))
    result = simulate(changed)
    assert service(result, "left-projection").state is ServiceState.PRIMARY
    assert reasons(service(result, "right-projection")) == {"throw_outside_declared_range"}
    stage = festival()
    wall = next(item for item in stage.components if item.device.id == "wall")
    changed = changed_component(stage, "wall", video=replace(wall.video, native_raster=Raster(700, 200)))
    assert reasons(service(simulate(changed), "led-video")) == {"native_raster_requires_mapping"}


def test_server_pixel_budget_accounts_for_concurrent_renders():
    twin = mapping()
    server = next(item for item in twin.components if item.device.id == "warp-server")
    smaller = changed_component(twin, "warp-server", video=replace(server.video, max_processing_pixels_s=Fraction(200_000_000)))
    result = simulate(smaller)
    assert service(result, "left-projection").state is ServiceState.PRIMARY
    assert reasons(service(result, "right-projection")) == {"device_capacity_exceeded"}
    load = next(item for item in result.loads if item.resource == "video/warp-server/out")
    assert load.used == Fraction(1920 * 1080 * 60_000, 1001)


def test_rated_and_estimated_delay_stages_are_distinct_and_unknown_delay_stays_unknown():
    twin = mapping()
    tracking = service(simulate(twin), "tracking")
    budget = tracking.attempts[0].latency
    assert (budget.total_ms, budget.rated_subtotal_ms, budget.estimated_subtotal_ms, budget.measured_subtotal_ms) == (5, 3, 2, 0)
    tight = replace(twin, services=tuple(replace(item, latency_limit_ms=Fraction(4)) if item.id == "tracking" else item
                                         for item in twin.services))
    assert reasons(service(simulate(tight), "tracking")) == {"latency_budget_exceeded"}
    missing = replace(twin, timing=twin.timing[:-1])
    outcome = service(simulate(missing), "tracking")
    assert reasons(outcome) == {"latency_budget_incomplete"} and outcome.attempts[0].latency.total_ms is None
    with pytest.raises(ValueError, match="ratings_and_estimates_only"):
        HopTiming("camera-coax", LatencyStage("fake measurement", Fraction(1), TimingBasis.MEASURED, "unsourced"))


def test_cycles_unknown_faults_changed_alternate_mode_and_disconnected_paths_fail_closed():
    twin = festival()
    clock = next(item for item in twin.services if item.id == "wall-sync")
    led = next(item for item in twin.services if item.id == "led-video")
    with pytest.raises(ValueError, match="cyclic_twin_dependency"):
        Simulator(replace(twin, services=(led, replace(clock, requires=("led-video",)))), on=AS_OF)
    with pytest.raises(ValueError, match="cyclic_twin_dependency"):
        simulate(changed_component(twin, "stage-clock", requires=("stage-clock",)))
    with pytest.raises(ValueError, match="unknown_twin_fault_subject"):
        simulate(twin, Fault(FaultKind.DEVICE, "invented-device"))
    with pytest.raises(ValueError, match="disconnected_or_cyclic"):
        simulate(replace(twin, services=(replace(led, routes=(Route("broken", ("main-wall", "spare-wall")),)), clock)))
    current = next(port.format for port in twin.ports if port.id == "spare-wall-in")
    with pytest.raises(ValueError, match="alternate_service_mode_mismatch"):
        simulate(changed_port(twin, "spare-wall-in", format=replace(current, width=1280)))


@pytest.mark.parametrize("name", NAMES)
def test_versioned_json_round_trip_preserves_topology_and_exact_modes(name):
    twin = fixture(name)
    raw = serializable({"schema": 1, "as_of": AS_OF, "twin": asdict(twin)})
    assert plan(raw) == (twin, AS_OF)


def test_cli_runs_a_private_scenario_and_does_not_log_its_ids(tmp_path, capsys):
    tmp_path.chmod(0o700)
    request, incident, output = (tmp_path / name for name in ("plan.json", "scenario.json", "review.json"))
    assert main(["--fixture", "festival-stage", "--emit-plan", "--output", str(request)]) == 0
    atomic_write(incident, {"faults": [{"kind": "device", "id": "main-server"}], "traffic": [], "manual_switches": []})
    assert main(["--plan", str(request), "--scenario", str(incident), "--output", str(output)]) == 0
    assert "main-server" not in capsys.readouterr().out
    report = json_private(output)
    assert report["schema"] == 1 and report["origin"] == "simulation_from_declared_inputs"
    assert next(item for item in report["services"] if item["id"] == "led-video")["state"] == "simulated_alternate"
    assert output.stat().st_mode & 0o777 == 0o600
    bad_output = tmp_path / "bad.json"
    incident.write_text(json.dumps({"faults": [{"kind": "device", "id": "unknown"}], "traffic": [], "manual_switches": []}))
    assert main(["--plan", str(request), "--scenario", str(incident), "--output", str(bad_output)]) == 2
    assert not bad_output.exists()


def test_malformed_private_timing_and_device_reference_return_generic_error(tmp_path, capsys):
    tmp_path.chmod(0o700)
    request, output = tmp_path / "plan.json", tmp_path / "report.json"
    raw = serializable({"schema": 1, "as_of": AS_OF, "twin": asdict(mapping())})
    timing = raw["twin"]["timing"][0]["stage"]
    timing["label"] = ["private input"]
    atomic_write(request, raw)
    args = ["--plan", str(request), "--output", str(output)]
    assert main(args) == 2
    timing["label"] = "synthetic ingress"
    raw["twin"]["components"][0]["device"]["manufacturer_url"] = 42
    atomic_write(request, raw, replace=True)
    assert main(args) == 2
    assert not output.exists()
    assert capsys.readouterr().err == '{"error":"invalid_or_unavailable_twin_input"}\n' * 2
