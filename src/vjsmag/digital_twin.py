"""Deterministic signal, dependency, capacity and failover simulation."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from fractions import Fraction
from graphlib import CycleError, TopologicalSorter

from .signal_budget import LatencyBudget, LatencyStage, bandwidth_budget
from .signal_types import Audio, Clock, ClockMethod, Direction, Equipment, Essence, HopKind, PathHop, Transport, Video
from .signals import Decision, ReviewedSpecifications, SignalGraph, Verdict
from .twin_types import Failover, Fault, FaultKind, Route, Scenario, Service, Twin


class ServiceState(StrEnum):
    PRIMARY = "simulated_primary"
    ALTERNATE = "simulated_alternate"
    MANUAL = "operator_switch_required"
    BLOCKED = "blocked_in_simulation"


_ACTIVE = frozenset({ServiceState.PRIMARY, ServiceState.ALTERNATE})


@dataclass(frozen=True)
class Finding:
    code: str
    subject: str
    check: str


@dataclass(frozen=True)
class Load:
    resource: str
    used: Fraction | None
    target: Fraction
    unit: str


@dataclass(frozen=True)
class RouteResult:
    id: str
    hops: tuple[Decision, ...]
    findings: tuple[Finding, ...]
    loads: tuple[Load, ...]
    latency: LatencyBudget | None


@dataclass(frozen=True)
class ServiceResult:
    id: str
    state: ServiceState
    selected: str | None
    switch_candidate: str | None
    blocking_dependencies: tuple[str, ...]
    attempts: tuple[RouteResult, ...]


@dataclass(frozen=True)
class DependencyGraph:
    devices: dict[str, tuple[str, ...]]
    domains_by_device: dict[str, tuple[str, ...]]
    services: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class Result:
    twin: str
    as_of: date
    services: tuple[ServiceResult, ...]
    loads: tuple[Load, ...]
    disabled_devices: tuple[str, ...]
    dependencies: DependencyGraph
    origin: str = "simulation_from_declared_inputs"
    stop_condition: str = "Stop before changing equipment. Resolve uncertain modes, capacity and safety with qualified staff."


@dataclass(frozen=True)
class Cut:
    fault: Fault
    lost_services: tuple[str, ...]
    manual_options: tuple[str, ...]
    automatic_alternates: tuple[str, ...]


@dataclass(frozen=True)
class Redundancy:
    baseline: Result
    single_failures: tuple[Cut, ...]
    excluded_services: tuple[str, ...]
    coverage: str = "single faults on active baseline paths and their declared dependencies"


@dataclass(frozen=True)
class _Route:
    route: Route
    terminal: str
    footprints: frozenset[Fault]
    findings: tuple[Finding, ...]
    decisions: tuple[Decision, ...]
    latency: LatencyBudget | None


def _topology(deps: dict[str, tuple[str, ...]], priorities: dict[str, int]) -> tuple[str, ...]:
    if any(set(required) - deps.keys() for required in deps.values()):
        raise ValueError("unknown_twin_dependency")
    queue = TopologicalSorter(deps)
    try:
        queue.prepare()
    except CycleError:
        raise ValueError("cyclic_twin_dependency") from None
    available = list(queue.get_ready())
    order = []
    while available:
        ready = min(available, key=lambda identifier: (priorities.get(identifier, 0), identifier))
        available.remove(ready)
        order.append(ready)
        queue.done(ready)
        available.extend(queue.get_ready())
    return tuple(order)


class Simulator:
    """Compile explicit routes once and allocate only active logical transmissions."""

    def __init__(self, twin: Twin, *, on: date, evidence: ReviewedSpecifications | None = None) -> None:
        if type(on) is not date:
            raise ValueError("twin_assessment_date_required")
        self.twin, self.on = twin, on
        self.components = {item.device.id: item for item in twin.components}
        self.ports = {port.id: port for port in twin.ports}
        self.hops = {hop.id: hop for hop in twin.hops}
        self.segments = {segment.id: segment for segment in twin.segments}
        self.services = {service.id: service for service in twin.services}
        self.graph = SignalGraph((component.device for component in twin.components), twin.ports, twin.hops, twin.segments)
        self.device_order = _topology({key: value.requires for key, value in self.components.items()}, {})
        self.service_order = _topology({key: value.requires for key, value in self.services.items()},
                                       {key: value.priority for key, value in self.services.items()})
        self.device_faults: dict[str, frozenset[Fault]] = {}
        for identifier in self.device_order:
            component = self.components[identifier]
            if set(component.domains) - set(twin.domains):
                raise ValueError("unknown_twin_failure_domain")
            cuts = {Fault(FaultKind.DEVICE, identifier), *(Fault(FaultKind.DOMAIN, domain) for domain in component.domains)}
            for prerequisite in component.requires:
                cuts.update(self.device_faults[prerequisite])
            self.device_faults[identifier] = frozenset(cuts)
        timing = {item.hop: item.stage for item in twin.timing}
        pins = {item.hop: item.binding for item in twin.conversions}
        if timing.keys() - self.hops.keys() or any(
            key not in self.hops or self.hops[key].kind is not HopKind.CONVERSION for key in pins
        ):
            raise ValueError("twin_assumption_references_invalid_hop")
        decisions = {key: self.graph.simulate_hop(key, on=on, evidence=evidence, conversion_pin=pins.get(key))
                     for key in self.hops}
        self.routes: dict[str, tuple[_Route, ...]] = {}
        reference_services: dict[str, set[Clock]] = {}
        for key in self.service_order:
            service = self.services[key]
            available_clocks = {clock for dependency in service.requires for clock in reference_services[dependency]}
            routes = tuple(self._compile(route, service, decisions, timing, available_clocks) for route in service.routes)
            sinks = tuple(self.ports[item.terminal] for item in routes)
            if len({(port.essence, port.format, port.clock) for port in sinks}) != 1:
                raise ValueError("alternate_service_mode_mismatch")
            if sinks[0].essence is Essence.SYNC and sinks[0].clock is not None:
                available_clocks.add(sinks[0].clock)
            reference_services[key] = available_clocks
            self.routes[key] = routes
        self.dependencies = DependencyGraph(
            {key: item.requires for key, item in sorted(self.components.items())},
            {key: item.domains for key, item in sorted(self.components.items())},
            {key: item.requires for key, item in sorted(self.services.items())},
        )

    def _compile(self, route: Route, service: Service, decisions: dict[str, Decision], timing: dict[str, LatencyStage],
                 available_clocks: set[Clock]) -> _Route:
        if set(route.hops) - self.hops.keys():
            raise ValueError("unknown_twin_route_hop")
        hops = tuple(self.hops[key] for key in route.hops)
        ports = (hops[0].source, *(hop.sink for hop in hops))
        if any(left.sink != right.source for left, right in zip(hops, hops[1:])) or len(set(ports)) != len(ports):
            raise ValueError("twin_route_disconnected_or_cyclic")
        if (self.ports[ports[0]].direction is not Direction.OUT or self.ports[ports[-1]].direction is not Direction.IN
                or self.ports[ports[-1]].device != service.target):
            raise ValueError("twin_route_must_start_at_output_and_end_at_target_input")
        devices = frozenset(self.ports[key].device for key in ports)
        footprints = {Fault(FaultKind.HOP, hop.id) for hop in hops}
        footprints.update(Fault(FaultKind.SEGMENT, hop.segment) for hop in hops if hop.segment is not None)
        for device in devices:
            footprints.update(self.device_faults[device])
        assessments = tuple(decisions[key] for key in route.hops)
        findings = [Finding(item.reason, item.hop, item.check.inspect) for item in assessments
                    if item.verdict is not Verdict.SIMULATED]
        source = self.components[self.ports[ports[0]].device].device
        if source.equipment in {Equipment.NETWORK, Equipment.CONVERTER, Equipment.DISTRIBUTION}:
            findings.append(Finding("upstream_source_missing", source.id, "Start the route at the actual originating source output."))
        for port_id in ports:
            findings.extend(self._mode(port_id))
            port = self.ports[port_id]
            if (port.essence in {Essence.VIDEO, Essence.AUDIO} and port.clock is not None
                    and port.clock.method in {ClockMethod.GENLOCK, ClockMethod.PTP, ClockMethod.WORD}
                    and port.clock not in available_clocks):
                findings.append(Finding("clock_dependency_unmodeled", port.id,
                                        "Declare a separate prerequisite clock service with the matching reference domain and profile."))
        latency = None
        if service.latency_limit_ms is not None:
            latency = self.graph.path_latency(route.hops, {hop: timing[hop] for hop in route.hops if hop in timing},
                                              limit_ms=service.latency_limit_ms)
            if latency.margin_ms is None or latency.margin_ms < 0:
                code = "latency_budget_incomplete" if latency.margin_ms is None else "latency_budget_exceeded"
                findings.append(Finding(code, route.id, "Review each delay stage and the end-to-end budget in the offline plan."))
        return _Route(route, ports[-1], frozenset(footprints), tuple(dict.fromkeys(findings)), assessments, latency)

    def _mode(self, port_id: str) -> list[Finding]:
        port = self.ports[port_id]
        owner = self.components[port.device]
        mode = port.format
        result = []
        if isinstance(mode, Video):
            if owner.video is not None:
                cap = owner.video
                if mode.width > cap.max_width or mode.height > cap.max_height or (mode.refresh_hz or mode.fps) > cap.max_refresh_hz:
                    result.append(Finding("video_mode_exceeds_device_limit", port.id, "Compare raster and cadence to the declared device mode."))
                panel = cap.native_raster
                if panel is not None and port.direction is Direction.IN and (panel.width, panel.height) != (mode.width, mode.height):
                    result.append(Finding("native_raster_requires_mapping", port.id, "Review the native canvas and declare an explicit scaling path."))
            if owner.throw is not None and port.direction is Direction.IN:
                placement = owner.throw
                if not placement.min_ratio <= placement.required_ratio <= placement.max_ratio:
                    result.append(Finding("throw_outside_declared_range", port.device, "Check axial distance, image width and lens selection in the plan."))
        if isinstance(mode, Audio) and owner.audio is not None:
            if mode.channels > owner.audio.max_channels or mode.sample_rate_hz > owner.audio.max_sample_rate_hz:
                result.append(Finding("audio_mode_exceeds_device_limit", port.id, "Review declared audio channel and sample-rate limits."))
        return result

    def _scenario(self, scenario: Scenario) -> tuple[frozenset[Fault], dict[str, Fraction]]:
        ids = {FaultKind.DEVICE: set(self.components), FaultKind.HOP: set(self.hops),
               FaultKind.SEGMENT: set(self.segments), FaultKind.DOMAIN: set(self.twin.domains)}
        if any(fault.id not in ids[fault.kind] for fault in scenario.faults):
            raise ValueError("unknown_twin_fault_subject")
        if set(scenario.manual_switches) - self.services.keys():
            raise ValueError("unknown_twin_manual_service")
        traffic = {item.segment: item.background_wire_bit_s for item in scenario.traffic}
        if traffic.keys() - self.segments.keys():
            raise ValueError("unknown_twin_traffic_segment")
        return frozenset(scenario.faults), traffic

    def _load(self, hops: frozenset[str], traffic: dict[str, Fraction]) -> tuple[tuple[Load, ...], tuple[Finding, ...]]:
        active = [self.hops[key] for key in sorted(hops)]
        used_segments: dict[str, list[Fraction | None]] = {}
        inputs: dict[str, PathHop] = {}
        physical_outputs: set[str] = set()
        findings = []
        for hop in active:
            if hop.sink in inputs:
                findings.append(Finding("competing_drivers", hop.sink, "Assign each logical receiving port or internal output one active driver."))
            inputs[hop.sink] = hop
            if hop.kind is not HopKind.LINK:
                continue
            if self.ports[hop.source].transport is not Transport.IP:
                if hop.source in physical_outputs:
                    findings.append(Finding("physical_fanout_requires_distribution", hop.source,
                                            "Declare a distribution device and a separate output for each physical connection."))
                physical_outputs.add(hop.source)
                continue
            if hop.segment is None:
                findings.append(Finding("shared_segment_required", hop.id, "Declare capacity and direction for the IP bottleneck."))
            else:
                used_segments.setdefault(hop.segment, []).append(hop.wire_bit_s)
        loads = []
        for key, rates in sorted(used_segments.items()):
            segment = self.segments[key]
            baseline = traffic.get(key, segment.background_wire_bit_s)
            target = segment.capacity_wire_bit_s * segment.target_fraction
            if baseline is None or any(rate is None for rate in rates):
                loads.append(Load(f"segment/{key}", None, target, "bit/s"))
                findings.append(Finding("network_load_unknown", key, "Fill in wire rates and background load for this direction."))
                continue
            budget = bandwidth_budget(tuple(rate for rate in rates if rate is not None), segment.capacity_wire_bit_s,
                                      segment.target_fraction, baseline)
            loads.append(Load(f"segment/{key}", budget.projected_wire_bit_s, target, "bit/s"))
            if budget.remaining_to_target_bit_s is not None and budget.remaining_to_target_bit_s < 0:
                findings.append(Finding("network_capacity_exceeded", key, "Reduce reserved traffic or choose an explicitly provisioned alternate path."))
        compute_loads, compute_findings = self._device_load(active, inputs)
        return tuple(loads) + compute_loads, tuple(findings) + compute_findings

    def _device_load(self, hops: list[PathHop], inputs: dict[str, PathHop]) -> tuple[tuple[Load, ...], tuple[Finding, ...]]:
        pixels: dict[tuple[str, Direction], Fraction] = {}
        fabric: dict[str, list[Fraction | None]] = {}
        for identifier in sorted({port for hop in hops for port in (hop.source, hop.sink)}):
            port = self.ports[identifier]
            cap = self.components[port.device].video
            if isinstance(port.format, Video) and cap is not None and cap.max_processing_pixels_s is not None:
                key = (port.device, port.direction)
                mode = port.format
                pixels[key] = pixels.get(key, Fraction(0)) + mode.width * mode.height * mode.fps
        for hop in hops:
            if hop.kind is not HopKind.PASSTHROUGH:
                continue
            identifier = self.ports[hop.source].device
            if self.components[identifier].fabric_bit_s is not None:
                ingress = inputs.get(hop.source)
                fabric.setdefault(identifier, []).append(ingress.wire_bit_s if ingress else None)
        loads = []
        for (device, direction), rate in sorted(pixels.items()):
            limits = self.components[device].video
            assert limits is not None and limits.max_processing_pixels_s is not None
            loads.append(Load(f"video/{device}/{direction}", rate, limits.max_processing_pixels_s, "pixel/s"))
        for device, rates in sorted(fabric.items()):
            limit = self.components[device].fabric_bit_s
            assert limit is not None
            load = sum((rate for rate in rates if rate is not None), Fraction(0)) if None not in rates else None
            loads.append(Load(f"fabric/{device}", load, limit, "bit/s"))
        findings = tuple(Finding("device_capacity_unknown" if item.used is None else "device_capacity_exceeded", item.resource,
                                 "Compare concurrent active streams with the declared per-direction processing or fabric budget.")
                         for item in loads if item.used is None or item.used > item.target)
        return tuple(loads), findings

    def simulate(self, scenario: Scenario = Scenario()) -> Result:
        faults, traffic = self._scenario(scenario)
        active_hops: frozenset[str] = frozenset()
        done: dict[str, ServiceResult] = {}
        for identifier in self.service_order:
            service = self.services[identifier]
            blocking = tuple(key for key in service.requires if done[key].state not in _ACTIVE)
            if blocking:
                done[identifier] = ServiceResult(identifier, ServiceState.BLOCKED, None, None, blocking, ())
                continue
            attempts = []
            state, selected, candidate = ServiceState.BLOCKED, None, None
            for index, path in enumerate(self.routes[identifier]):
                failures = tuple(Finding("simulated_fault", f"{fault.kind}/{fault.id}",
                                         "Trace the affected path and its declared dependencies in the offline plan.")
                                 for fault in sorted(faults & path.footprints))
                loads: tuple[Load, ...] = ()
                findings = failures + path.findings
                reserved = active_hops | frozenset(path.route.hops)
                if not findings:
                    loads, findings = self._load(reserved, traffic)
                attempts.append(RouteResult(path.route.id, path.decisions, findings, loads, path.latency))
                if findings:
                    continue
                if index and service.failover is Failover.MANUAL and identifier not in scenario.manual_switches:
                    state, candidate = ServiceState.MANUAL, path.route.id
                else:
                    active_hops = reserved
                    state = ServiceState.ALTERNATE if index else ServiceState.PRIMARY
                    selected = path.route.id
                break
            done[identifier] = ServiceResult(identifier, state, selected, candidate, (), tuple(attempts))
        loads, _ = self._load(active_hops, traffic)
        disabled = tuple(sorted(key for key, refs in self.device_faults.items() if faults & refs))
        return Result(self.twin.id, self.on, tuple(done.values()), loads, disabled, self.dependencies)

    def audit(self) -> Redundancy:
        baseline = self.simulate()
        ready = {item.id: item.selected for item in baseline.services if item.state in _ACTIVE}
        candidates: set[Fault] = set()
        for identifier, selected in ready.items():
            path = next(path for path in self.routes[identifier] if path.route.id == selected)
            candidates.update(path.footprints)
        cuts = []
        for fault in sorted(candidates):
            state = self.simulate(Scenario((fault,)))
            lost = tuple(item.id for item in state.services if item.id in ready and item.state not in _ACTIVE)
            manual = tuple(item.id for item in state.services if item.id in ready and item.state is ServiceState.MANUAL)
            automatic = tuple(item.id for item in state.services if item.id in ready and item.state in _ACTIVE
                              and item.selected != ready[item.id])
            cuts.append(Cut(fault, lost, manual, automatic))
        return Redundancy(baseline, tuple(cuts), tuple(sorted(self.services.keys() - ready.keys())))
