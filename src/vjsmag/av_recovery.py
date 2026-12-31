"""Simulated recovery and explicit operator attestation for incident follow-up."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from .av_incidents import (
    Baseline, FallbackKind, Incident, Probe, Report, Sample, SampleOrigin, Stop, Symptom, _scheduled_rates, diagnose,
)
from .av_operations import BuildPin, Role, duration_ms, identifier
from .lineage import text
from .signals import SignalGraph


@dataclass(frozen=True)
class FixAttempt:
    action: str
    applied_at_ms: int
    stability_ms: int
    test_context: str

    def __post_init__(self) -> None:
        text(self.action, limit=384)
        text(self.test_context, limit=384)
        duration_ms(self.applied_at_ms)
        duration_ms(self.stability_ms, maximum=3_600_000)
        if self.stability_ms < 5000:
            raise ValueError("insufficient_operations_retest_interval")


class Recovery(StrEnum):
    OPEN = "open"
    SIMULATED_RECOVERY = "simulated_recovery"
    OPERATOR_VERIFIED_FIX = "operator_verified_fix"


@dataclass(frozen=True)
class Resolution:
    status: Recovery
    reason: str
    report: Report
    attempt: FixAttempt | None = None
    verifier: str | None = None


@dataclass(frozen=True)
class Handoff:
    incident_id: str
    baseline_digest: str
    from_role: Role
    to_role: Role
    observed_at_ms: int
    stop: Stop
    follow_up: str
    acknowledgement: str


def prepare_handoff(report: Report, from_role: Role, to_role: Role) -> Handoff:
    if type(from_role) is not Role or type(to_role) is not Role:
        raise ValueError("operations_handoff_requires_roles")
    return Handoff(report.incident.id, report.baseline_digest, from_role, to_role, report.observed_at_ms, report.stop,
                   report.stop_condition, "Ask the receiving operator to confirm ownership and repeat the next checkpoint.")


def _retest(report: Report, graph: SignalGraph, baseline: Baseline, attempt: FixAttempt) -> str:
    if report.stop not in {Stop.CALLER, Stop.DEADLINE, Stop.REDUNDANCY}:
        return "incident_scope_or_specialist_hold"
    incident = report.incident
    if not incident.opened_ms < attempt.applied_at_ms < report.observed_at_ms:
        return "attempt_outside_observation_window"
    samples = tuple(item for item in report.observations if item.patch == incident.patch)
    if not any(item.probe is Probe.OUTPUT_HEALTHY and item.value is False and item.at_ms < attempt.applied_at_ms
               for item in samples):
        return "missing_before_observation"
    after = tuple(item for item in samples if item.at_ms > attempt.applied_at_ms)
    health = [item for item in after if item.probe is Probe.OUTPUT_HEALTHY]
    if (len(health) < 2 or health[0].at_ms - health[-1].at_ms < attempt.stability_ms
            or any(item.value is not True for item in health)):
        return "stable_return_unconfirmed"
    end, start = health[0].at_ms, health[-1].at_ms
    latest: dict[Probe, Sample] = {}
    for item in after:
        latest.setdefault(item.probe, item)

    def matches(probe: Probe, expected: object) -> bool:
        return expected is not None and (item := latest.get(probe)) is not None and (
            start <= item.at_ms <= end and item.value == expected
        )

    def counter_covers(item: Sample) -> bool:
        return item.window is not None and item.window.start_ms <= start and item.window.end_ms == end and (
            item.window.start_ms > attempt.applied_at_ms
        )

    patch = next(row for row in baseline.plan.patches if row.id == incident.patch)
    match incident.symptom:
        case Symptom.MISSING_NDI:
            passed = matches(Probe.SENDER_PUBLISHING, True) and matches(Probe.RECEIVER_DISCOVERY, True)
        case Symptom.WRONG_REFRESH:
            passed = all(matches(probe, value) for probe, value in _scheduled_rates(graph, patch.hops).items())
        case Symptom.INTERMITTENT_HDMI:
            errors = latest.get(Probe.HDMI_ERRORS)
            passed = matches(Probe.SINK_LOCK, True) and errors is not None and errors.value == 0 and counter_covers(errors)
        case Symptom.NETWORK_LOSS:
            counters = (latest.get(Probe.QUEUE_DROPS), latest.get(Probe.RECEIVER_LOSS))
            passed = all(item is not None and item.value == 0 and counter_covers(item) for item in counters)
        case Symptom.WRONG_SERVER_ROUTE:
            passed = matches(Probe.ROUTED_BUS, patch.expected_bus)
        case Symptom.FAILED_REDUNDANCY:
            passed = report.fallback.kind is FallbackKind.STANDBY and matches(Probe.FAILOVER_CHECK, True)
    return "retest_observed" if passed else "symptom_specific_retest_unconfirmed"


def simulate(
    baseline: Baseline, graph: SignalGraph, builds: tuple[BuildPin, ...], incident: Incident,
    observations: Iterable[Sample], *, now_ms: int, attempt: FixAttempt | None = None,
) -> Resolution:
    """Replay fixture observations. The strongest result is simulated recovery."""
    report = diagnose(baseline, graph, builds, incident, observations, now_ms=now_ms)
    if any(item.origin is not SampleOrigin.SYNTHETIC for item in report.observations):
        return Resolution(Recovery.OPEN, "synthetic_observations_required", report, attempt)
    result = "no_retest" if attempt is None else _retest(report, graph, baseline, attempt)
    return Resolution(Recovery.SIMULATED_RECOVERY if result == "retest_observed" else Recovery.OPEN, result, report, attempt)


def attest_fix(
    baseline: Baseline, graph: SignalGraph, builds: tuple[BuildPin, ...], incident: Incident,
    observations: Iterable[Sample], *, now_ms: int, attempt: FixAttempt, authenticated_operator: str,
    authorized_operators: frozenset[str],
) -> Resolution:
    """Attach the authenticated operator's explicit attestation to a qualifying recorded retest.

    The host invokes this only for private operator observations with trusted provenance.
    Fixture and incident imports have no path to this operation.
    """
    identifier(authenticated_operator)
    if authenticated_operator not in authorized_operators:
        raise PermissionError("authorized_av_operator_required")
    report = diagnose(baseline, graph, builds, incident, observations, now_ms=now_ms)
    if any(item.origin is not SampleOrigin.OPERATOR for item in report.observations):
        return Resolution(Recovery.OPEN, "operator_observations_required", report, attempt)
    result = _retest(report, graph, baseline, attempt)
    if result != "retest_observed":
        return Resolution(Recovery.OPEN, result, report, attempt)
    return Resolution(Recovery.OPERATOR_VERIFIED_FIX, result, report, attempt, authenticated_operator)
