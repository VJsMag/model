"""Read-only incident reports and bounded replay of recorded observations."""

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from enum import StrEnum
from fractions import Fraction
from itertools import islice
import json
import re

from .av_operations import BuildPin, OperationsPlan, Phase, Specialist, bind_patches, duration_ms, identifier
from .evidence import stable_id
from .lineage import text
from .signal_types import Port, Protocol, Transport, Video
from .signals import SignalGraph


class Symptom(StrEnum):
    MISSING_NDI = "missing_ndi"
    WRONG_REFRESH = "wrong_refresh"
    INTERMITTENT_HDMI = "intermittent_hdmi"
    NETWORK_LOSS = "network_loss"
    WRONG_SERVER_ROUTE = "wrong_server_route"
    FAILED_REDUNDANCY = "failed_redundancy"


class Probe(StrEnum):
    SOURCE_PREVIEW = "source_preview"
    SENDER_PUBLISHING = "sender_publishing"
    RECEIVER_DISCOVERY = "receiver_discovery"
    OUTPUT_REFRESH_HZ = "output_refresh_hz"
    SINK_REFRESH_HZ = "sink_refresh_hz"
    SINK_LOCK = "sink_lock"
    HDMI_ERRORS = "hdmi_errors"
    UTILIZATION_PERMILLE = "utilization_permille"
    QUEUE_DROPS = "queue_drops"
    RECEIVER_LOSS = "receiver_loss"
    ROUTED_BUS = "routed_bus"
    OUTPUT_HEALTHY = "output_healthy"
    STANDBY_MONITOR = "standby_monitor"
    FAILOVER_CHECK = "failover_check"


class Hazard(StrEnum):
    MAINS_DISTRESS = "mains_distress"
    STRUCTURAL_MOVEMENT = "structural_movement"
    RIGGING_MOVEMENT = "rigging_movement"
    LASER_BOUNDARY = "laser_boundary"


SPECIALISTS = {
    Hazard.MAINS_DISTRESS: Specialist.ELECTRICAL,
    Hazard.STRUCTURAL_MOVEMENT: Specialist.STRUCTURAL,
    Hazard.RIGGING_MOVEMENT: Specialist.RIGGING,
    Hazard.LASER_BOUNDARY: Specialist.LASER,
}

_COUNTERS = frozenset({Probe.HDMI_ERRORS, Probe.UTILIZATION_PERMILLE, Probe.QUEUE_DROPS, Probe.RECEIVER_LOSS})
_RATES = frozenset({Probe.OUTPUT_REFRESH_HZ, Probe.SINK_REFRESH_HZ})


@dataclass(frozen=True)
class Window:
    start_ms: int
    end_ms: int

    def __post_init__(self) -> None:
        duration_ms(self.start_ms)
        duration_ms(self.end_ms)
        if self.end_ms <= self.start_ms:
            raise ValueError("invalid_operations_measurement_window")


class SampleOrigin(StrEnum):
    SYNTHETIC = "synthetic"
    OPERATOR = "operator"


@dataclass(frozen=True)
class Sample:
    patch: str
    probe: Probe
    value: bool | int | Fraction | str
    at_ms: int
    reference: str
    window: Window | None = None
    monitor: str | None = None
    origin: SampleOrigin = SampleOrigin.SYNTHETIC

    def __post_init__(self) -> None:
        identifier(self.patch)
        text(self.reference, limit=256)
        duration_ms(self.at_ms)
        if type(self.probe) is not Probe or type(self.origin) is not SampleOrigin:
            raise ValueError("invalid_operations_probe")
        if self.probe in _RATES:
            valid = type(self.value) is Fraction and 0 < self.value <= 1000 and self.value.denominator <= 1_000_000
        elif self.probe in _COUNTERS:
            upper = 1000 if self.probe is Probe.UTILIZATION_PERMILLE else 10**12
            valid = type(self.value) is int and 0 <= self.value <= upper
        elif self.probe is Probe.ROUTED_BUS:
            valid = type(self.value) is str
            if isinstance(self.value, str):
                identifier(self.value)
        else:
            valid = type(self.value) is bool
        if not valid:
            raise ValueError("operations_probe_value_mismatch")
        if self.probe in _COUNTERS:
            if type(self.window) is not Window or self.window.end_ms != self.at_ms:
                raise ValueError("measurement_requires_aligned_window")
        elif self.window is not None:
            raise ValueError("unexpected_operations_measurement_window")
        if self.probe is Probe.STANDBY_MONITOR:
            if self.monitor is None:
                raise ValueError("standby_monitor_required")
            identifier(self.monitor)
        elif self.monitor is not None:
            raise ValueError("unexpected_operations_monitor")


@dataclass(frozen=True)
class Incident:
    id: str
    baseline_digest: str
    symptom: Symptom
    patch: str
    phase: Phase
    opened_ms: int
    deadline_ms: int
    hazards: tuple[Hazard, ...] = ()

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.patch)
        if type(self.baseline_digest) is not str or not re.fullmatch(r"[a-f0-9]{64}", self.baseline_digest):
            raise ValueError("invalid_incident_baseline_digest")
        if type(self.symptom) is not Symptom or type(self.phase) is not Phase:
            raise ValueError("invalid_operations_incident")
        duration_ms(self.opened_ms)
        duration_ms(self.deadline_ms)
        if self.deadline_ms <= self.opened_ms:
            raise ValueError("diagnostic_deadline_must_follow_incident")
        if (type(self.hazards) is not tuple or any(type(value) is not Hazard for value in self.hazards)
                or len(set(self.hazards)) != len(self.hazards)):
            raise ValueError("invalid_operations_hazards")


@dataclass(frozen=True)
class Baseline:
    """Trusted local declaration frozen before the exercise or operator observation."""

    plan: OperationsPlan
    bindings: tuple[tuple[str, tuple[str, ...]], ...]

    @classmethod
    def capture(cls, plan: OperationsPlan, graph: SignalGraph) -> "Baseline":
        return cls(plan, bind_patches(plan, graph))

    @property
    def digest(self) -> str:
        data = json.dumps(asdict(self), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return stable_id("av-operations-baseline-v1", data)


@dataclass(frozen=True)
class Check:
    priority: int
    probe: Probe | None
    action: str
    checkpoint: str


@dataclass(frozen=True)
class Hypothesis:
    code: str
    observations: tuple[Sample, ...]


class Stop(StrEnum):
    SPECIALIST = "specialist_boundary"
    BASELINE = "baseline_mismatch"
    PATCH = "unknown_incident_patch"
    SYMPTOM_MAPPING = "symptom_outside_patch"
    TELEMETRY = "unreconciled_observations"
    DEADLINE = "diagnostic_deadline_reached"
    REDUNDANCY = "standby_unconfirmed"
    CALLER = "show_caller_decision"


class FallbackKind(StrEnum):
    HOLD = "hold_and_notify"
    STANDBY = "request_show_caller_standby_review"


@dataclass(frozen=True)
class Fallback:
    kind: FallbackKind
    action: str
    checkpoint: str
    patch: str | None = None


@dataclass(frozen=True)
class Report:
    incident: Incident
    baseline_digest: str
    observed_at_ms: int
    observations: tuple[Sample, ...]
    hypotheses: tuple[Hypothesis, ...]
    sequence: tuple[Check, ...]
    fallback: Fallback
    stop: Stop
    stop_condition: str
    referrals: tuple[Specialist, ...]
    notices: tuple[str, ...] = ()


def _checks(*entries: tuple[Probe | None, str, str]) -> tuple[Check, ...]:
    return tuple(Check(priority, probe, action, checkpoint)
                 for priority, (probe, action, checkpoint) in enumerate(entries, start=1))


_STEPS = {
    Symptom.MISSING_NDI: _checks(
        (Probe.SOURCE_PREVIEW, "Check the sender's existing local preview.", "The designated source is playing in preview."),
        (Probe.SENDER_PUBLISHING, "Read the publisher status for the scheduled source.", "The expected feed is reported published."),
        (Probe.RECEIVER_DISCOVERY, "Inspect the receiver's current discovery view.", "The expected source identifier appears."),
        (Probe.OUTPUT_HEALTHY, "Observe the designated confidence return.", "The expected picture and required access services remain present."),
    ),
    Symptom.WRONG_REFRESH: _checks(
        (Probe.OUTPUT_REFRESH_HZ, "Read the source's negotiated output refresh.", "The exact output rational matches the rider."),
        (Probe.SINK_REFRESH_HZ, "Read the sink's negotiated input refresh.", "The sink reports the same exact refresh as the schedule."),
        (Probe.OUTPUT_HEALTHY, "Observe return stability with the scheduled test content.", "The return stays stable and in cadence."),
    ),
    Symptom.INTERMITTENT_HDMI: _checks(
        (Probe.SOURCE_PREVIEW, "Check the sender preview independently of the link.", "The source persists during the reported interruption."),
        (Probe.SINK_LOCK, "Read the sink's available lock history.", "Lock changes are timestamped against the interruption."),
        (Probe.HDMI_ERRORS, "Compare retained link error deltas for that interval.", "A measured error delta or missing counter is recorded."),
        (Probe.OUTPUT_HEALTHY, "Observe the confidence return during an approved off-air check.", "The negotiated format and return remain stable."),
    ),
    Symptom.NETWORK_LOSS: _checks(
        (Probe.RECEIVER_LOSS, "Read receiver loss for the affected stream.", "The receiver counter delta covers the fault interval."),
        (Probe.QUEUE_DROPS, "Ask the network owner for retained egress drop counters.", "The correct direction and interval match the receiver observation."),
        (Probe.UTILIZATION_PERMILLE, "Compare utilization for the same directional window.", "Utilization and drops are recorded with their measurement window."),
        (Probe.OUTPUT_HEALTHY, "Confirm recovery on the confidence return.", "Picture and accessibility services are stable under representative load."),
    ),
    Symptom.WRONG_SERVER_ROUTE: _checks(
        (Probe.SOURCE_PREVIEW, "Identify the intended composition in local preview.", "The correct asset is present in the scheduled composition."),
        (Probe.ROUTED_BUS, "Read the assigned output bus against the patch list.", "The assigned bus matches the scheduled output identifier."),
        (Probe.OUTPUT_HEALTHY, "Compare the receiving confidence view to the called cue.", "The destination shows the scheduled content and required access services."),
    ),
    Symptom.FAILED_REDUNDANCY: _checks(
        (Probe.OUTPUT_HEALTHY, "Observe the primary confidence return.", "The affected path and scheduled audience output are identified."),
        (Probe.STANDBY_MONITOR, "Read the designated standby confidence checks.", "Each required independent standby monitor has a fresh passing sample."),
        (None, "Review common failure domains with the show caller.", "Shared dependencies and the decision to hold or review standby are recorded."),
    ),
}
_HOLD = Fallback(FallbackKind.HOLD, "Hold the affected cue and notify the show caller through the venue procedure.",
                 "The show caller acknowledges the hold and confirms the next audience-facing decision.")
_STOP_TEXT = {
    Stop.SPECIALIST: "Stop affected work when a specialist hazard is reported. Refer it through the venue procedure.",
    Stop.BASELINE: "Stop when the show revision, route bindings or equipment builds lack an exact current match.",
    Stop.PATCH: "Hold until the affected path is identified in the current patch list.",
    Stop.SYMPTOM_MAPPING: "Hold until the symptom is mapped to a path of the expected signal type.",
    Stop.TELEMETRY: "Hold when supplied observations conflict or fall outside the incident scope.",
    Stop.DEADLINE: "Stop diagnosis at the agreed deadline. Hand off the open incident and observations.",
    Stop.REDUNDANCY: "Hold the changeover while standby independence or its current confidence checks are unconfirmed.",
    Stop.CALLER: "Stop before changing an audience output. The show caller owns the next decision.",
}


def _within_scope(sample: Sample, incident: Incident, now_ms: int, routes: set[str]) -> bool:
    start = incident.opened_ms if sample.probe is not Probe.STANDBY_MONITOR else 0
    return (sample.patch in routes and start <= sample.at_ms <= now_ms
            and (sample.window is None or sample.window.start_ms >= start))


def _sample_index(samples: tuple[Sample, ...]) -> dict[tuple[str, Probe, str | None], Sample]:
    recent: dict[tuple[str, Probe, str | None], Sample] = {}
    seen: dict[tuple[str, Probe, str | None, int], Sample] = {}
    for item in samples:
        key = (item.patch, item.probe, item.monitor)
        prior = seen.get((*key, item.at_ms))
        if prior is not None and (item.value, item.window) != (prior.value, prior.window):
            raise ValueError("conflicting_operations_observations")
        seen[*key, item.at_ms] = item
        recent.setdefault(key, item)
    return recent


def _hypotheses(
    incident: Incident, signal: dict[Probe, Sample], expected_hz: dict[Probe, Fraction | None], bus: str,
) -> tuple[Hypothesis, ...]:
    results = []

    def if_value(code: str, probe: Probe, expected: object) -> None:
        if (item := signal.get(probe)) is not None and item.value == expected:
            results.append(Hypothesis(code, (item,)))

    match incident.symptom:
        case Symptom.MISSING_NDI:
            if_value("sender_source_unavailable", Probe.SOURCE_PREVIEW, False)
            if_value("publisher_inactive", Probe.SENDER_PUBLISHING, False)
            if_value("receiver_discovery_or_scope", Probe.RECEIVER_DISCOVERY, False)
        case Symptom.WRONG_REFRESH:
            for probe, scheduled in expected_hz.items():
                if scheduled is not None and (item := signal.get(probe)) is not None and item.value != scheduled:
                    results.append(Hypothesis(f"{probe.value}_differs_from_schedule", (item,)))
        case Symptom.INTERMITTENT_HDMI:
            if_value("sender_source_unavailable", Probe.SOURCE_PREVIEW, False)
            if_value("sink_lock_interruption", Probe.SINK_LOCK, False)
            errors = signal.get(Probe.HDMI_ERRORS)
            if errors is not None and errors.value != 0:
                results.append(Hypothesis("link_integrity_or_negotiation", (errors,)))
        case Symptom.NETWORK_LOSS:
            load = signal.get(Probe.UTILIZATION_PERMILLE)
            drops = signal.get(Probe.QUEUE_DROPS)
            loss = signal.get(Probe.RECEIVER_LOSS)
            high_load = load is not None and type(load.value) is int and load.value >= 900
            if (drops is not None and loss is not None and drops.window == loss.window
                    and drops.value != 0 and loss.value != 0):
                if high_load and load is not None and load.window == drops.window:
                    results.append(Hypothesis("directional_congestion_correlated", (loss, drops, load)))
                else:
                    results.append(Hypothesis("queue_and_receiver_loss_correlated", (loss, drops)))
            elif high_load and load is not None:
                results.append(Hypothesis("high_load_needs_correlated_counters", (load,)))
        case Symptom.WRONG_SERVER_ROUTE:
            if_value("sender_source_unavailable", Probe.SOURCE_PREVIEW, False)
            if (item := signal.get(Probe.ROUTED_BUS)) is not None and item.value != bus:
                results.append(Hypothesis("unexpected_server_bus", (item,)))
        case Symptom.FAILED_REDUNDANCY:
            if_value("primary_confidence_unavailable", Probe.OUTPUT_HEALTHY, False)
    return tuple(results)


def _fallback(
    baseline: Baseline, graph: SignalGraph, incident: Incident, now_ms: int,
    samples: dict[tuple[str, Probe, str | None], Sample],
) -> Fallback:
    plan = baseline.plan
    standby = next((item for item in plan.redundancy if item.primary == incident.patch), None)
    if standby is None:
        return _HOLD
    patches = {patch.id: patch for patch in plan.patches}
    primary, alternate = patches[standby.primary], patches[standby.standby]
    primary_devices = {port.device for port in graph.path_ports(primary.hops)}
    alternate_devices = {port.device for port in graph.path_ports(alternate.hops)}
    if (primary_devices & alternate_devices or not primary.failure_domains or not alternate.failure_domains
            or set(primary.failure_domains).intersection(alternate.failure_domains)):
        return _HOLD
    active_io = tuple(entry for entry in plan.io if entry.available_from_ms <= now_ms < entry.release_by_ms)
    if {primary.id, alternate.id} - {row.patch for row in active_io}:
        return _HOLD
    primary_access = {service for row in active_io if row.patch == primary.id for service in row.accessibility}
    standby_access = {service for row in active_io if row.patch == alternate.id for service in row.accessibility}
    if primary_access - standby_access:
        return _HOLD
    for monitor in standby.required_monitors:
        sample = samples.get((alternate.id, Probe.STANDBY_MONITOR, monitor))
        if sample is None or sample.value is not True or now_ms - sample.at_ms > standby.max_age_ms:
            return _HOLD
    return Fallback(FallbackKind.STANDBY, "Request an off-air standby review by the show caller and assigned operators.",
                    "Confirm the scheduled output and required access services on the independent standby return.", alternate.id)


def _supports_checks(ports: tuple[Port, ...], symptom: Symptom) -> bool:
    match symptom:
        case Symptom.MISSING_NDI:
            return any(port.protocol is Protocol.NDI for port in ports)
        case Symptom.INTERMITTENT_HDMI:
            return any(port.protocol is Protocol.HDMI for port in ports)
        case Symptom.NETWORK_LOSS:
            return any(port.transport is Transport.IP for port in ports)
        case Symptom.WRONG_REFRESH:
            return isinstance(ports[0].format, Video) or isinstance(ports[-1].format, Video)
    return True


def diagnose(
    baseline: Baseline, graph: SignalGraph, observed_builds: tuple[BuildPin, ...], incident: Incident,
    observations: Iterable[Sample], *, now_ms: int,
) -> Report:
    """Produce an advisory report. The host supplies the saved baseline and actual inventory."""
    duration_ms(now_ms)
    if now_ms < incident.opened_ms:
        raise ValueError("report_time_precedes_incident")
    seen = tuple(islice(observations, 257))
    if len(seen) > 256 or any(type(item) is not Sample for item in seen):
        raise ValueError("invalid_operations_observation_batch")
    samples = tuple(sorted(seen, key=lambda item: (-item.at_ms, item.patch, item.probe, item.monitor or "", item.reference,
                                                  str(item.value), item.window.start_ms if item.window else -1)))
    refs = tuple(sorted({SPECIALISTS[hazard] for hazard in incident.hazards}))

    def held(stop: Stop, action: str, checkpoint: str, *, accepted: tuple[Sample, ...] = (),
             notices: tuple[str, ...] = ()) -> Report:
        return Report(incident, baseline.digest, now_ms, accepted, (), _checks((None, action, checkpoint)),
                      _HOLD, stop, _STOP_TEXT[stop], refs, notices)

    if refs:
        return held(Stop.SPECIALIST, "Stop affected work and hand off to the venue and listed specialists.",
                    "The venue acknowledges the report and takes ownership of the affected area.")
    plan = baseline.plan
    patch = next((item for item in plan.patches if item.id == incident.patch), None)
    if patch is None:
        return held(Stop.PATCH, "Ask the operator to identify the affected route on the patch sheet.",
                    "The affected source and destination have matching labels.")
    try:
        topology_matches = bind_patches(plan, graph) == baseline.bindings
    except (ValueError, KeyError):
        topology_matches = False
    if (incident.baseline_digest != baseline.digest or not topology_matches
            or len(observed_builds) != len(plan.builds) or set(observed_builds) != set(plan.builds)):
        return held(Stop.BASELINE, "Compare the latest patch revision and device versions with the saved baseline.",
                    "The operator has a matching exact plan and deployment or opens a revision discrepancy.")
    if not _supports_checks(graph.path_ports(patch.hops), incident.symptom):
        return held(Stop.SYMPTOM_MAPPING, "Compare the reported symptom with the affected route's transport and essence.",
                    "The technician identifies the correct signal path and updates the report.")
    standby = next((row for row in plan.redundancy if row.primary == incident.patch), None)
    routes = {incident.patch} if standby is None else {incident.patch, standby.standby}
    allowed_monitors = {(item.patch, item.id) for item in plan.monitors if item.patch in routes}
    scoped = tuple(sample for sample in samples if _within_scope(sample, incident, now_ms, routes)
                   and (sample.monitor is None or (sample.patch, sample.monitor) in allowed_monitors))
    if len(scoped) != len(samples):
        return held(Stop.TELEMETRY, "Reconcile report timestamps, patch labels and monitor IDs.",
                    "Only observations from the incident and its assigned standby remain.", accepted=scoped,
                    notices=(f"Excluded {len(samples) - len(scoped)} out-of-scope observations.",))
    if len({sample.origin for sample in samples}) > 1:
        return held(Stop.TELEMETRY, "Separate rehearsal data from operator observations.",
                    "Every observation retained for diagnosis has the same trusted origin.")
    try:
        current = _sample_index(samples)
    except ValueError:
        return held(Stop.TELEMETRY, "Reconcile conflicting observer readings before proceeding.",
                    "The report retains the conflicting readings and their references.", accepted=samples)
    signal = {probe: item for (route, probe, monitor), item in current.items() if route == patch.id and monitor is None}
    expected = _scheduled_rates(graph, patch.hops)
    hypotheses = _hypotheses(incident, signal, expected, patch.expected_bus)
    if now_ms >= incident.deadline_ms:
        handoff = _checks((None, "Send the unresolved observations to the show caller and named route owner.",
                            "The next operator acknowledges the time limit and open checkpoints."))
        return Report(incident, baseline.digest, now_ms, samples, hypotheses, handoff, _HOLD, Stop.DEADLINE,
                      _STOP_TEXT[Stop.DEADLINE], ())
    fallback = _fallback(baseline, graph, incident, now_ms, current)
    stop = Stop.REDUNDANCY if incident.symptom is Symptom.FAILED_REDUNDANCY and fallback.kind is FallbackKind.HOLD else Stop.CALLER
    notices = ("An endpoint refresh is unspecified in this route.",) if None in expected.values() and (
        incident.symptom is Symptom.WRONG_REFRESH
    ) else ()
    return Report(incident, baseline.digest, now_ms, samples, hypotheses, _STEPS[incident.symptom], fallback,
                  stop, _STOP_TEXT[stop], (), notices)


def _scheduled_rates(graph: SignalGraph, hops: tuple[str, ...]) -> dict[Probe, Fraction | None]:
    ports = graph.path_ports(hops)
    return {probe: port.format.refresh_hz if isinstance(port.format, Video) else None
            for probe, port in ((Probe.OUTPUT_REFRESH_HZ, ports[0]), (Probe.SINK_REFRESH_HZ, ports[-1]))}
