"""Evaluate recorded or simulated signals without issuing device commands."""

from dataclasses import dataclass, field
from enum import StrEnum

from .led_planning import Finding, Path, PortKey, Severity, Subject, Topology, check_clock, check_mode, estimate
from .led_types import Address, Mode, PanelTiming, Plan
from .lineage import text
from .signal_types import Clock


class State(StrEnum):
    UP = "up"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FeedObservation:
    id: str
    state: State
    input_mode: Mode | None
    clock: Clock | None

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        if type(self.state) is not State:
            raise ValueError("invalid_observed_feed_state")


@dataclass(frozen=True)
class RunObservation:
    processor: str
    output_port: str
    state: State
    panel_timing: PanelTiming | None
    addresses: tuple[Address, ...] | None

    def __post_init__(self) -> None:
        text(self.processor, limit=128)
        text(self.output_port, limit=128)
        if type(self.state) is not State or (self.addresses is not None and len(self.addresses) > 1024):
            raise ValueError("invalid_observed_output")

    @property
    def key(self) -> PortKey:
        return self.processor, self.output_port


@dataclass(frozen=True)
class Snapshot:
    reference: str
    feeds: tuple[FeedObservation, ...] = ()
    runs: tuple[RunObservation, ...] = ()
    dropped_server_outputs: frozenset[str] = frozenset()
    missing_cabinets: frozenset[str] = frozenset()
    failed_domains: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        text(self.reference, limit=256)
        if (len(self.feeds) > 64 or len(self.runs) > 128 or len({item.id for item in self.feeds}) != len(self.feeds)
                or len({item.key for item in self.runs}) != len(self.runs)):
            raise ValueError("invalid_observation_inventory")
        for group in (self.dropped_server_outputs, self.missing_cabinets, self.failed_domains):
            if len(group) > 1024:
                raise ValueError("invalid_observation_inventory")
            for value in group:
                text(value, limit=128)


class CabinetStatus(StrEnum):
    PRIMARY = "modeled_primary_available"
    BACKUP = "modeled_backup_available"
    DOWN = "modeled_no_path"
    UNKNOWN = "insufficient_path_observations"


@dataclass(frozen=True)
class CabinetOutcome:
    id: str
    status: CabinetStatus
    candidate: Path | None
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class FaultReport:
    observation: str
    cabinets: tuple[CabinetOutcome, ...]
    status: str = field(default="diagnostic_model_only", init=False)


def _observe(topo: Topology, plan: Plan, snapshot: Snapshot) -> set[Finding]:
    feeds = {item.id: item for item in snapshot.feeds}
    runs = {item.key: item for item in snapshot.runs}
    domains = {item.failure_domain for group in (plan.processors, plan.outputs, plan.feeds, plan.runs) for item in group}
    if plan.clock_failure_domain is not None:
        domains.add(plan.clock_failure_domain)
    if (feeds.keys() - topo.feeds.keys() or runs.keys() - topo.runs.keys()
            or snapshot.dropped_server_outputs - topo.outputs.keys() or snapshot.missing_cabinets - topo.cabinets.keys()
            or snapshot.failed_domains - domains):
        raise ValueError("observation_references_unknown_equipment")
    findings = {Finding(("cabinet", item), "cabinet_missing", Severity.BLOCKED) for item in snapshot.missing_cabinets}
    for key, feed in topo.feeds.items():
        obs = feeds.get(key)
        subject: Subject = ("feed", key)
        if feed.server_output in snapshot.dropped_server_outputs:
            findings.add(Finding(subject, "server_output_dropped", Severity.BLOCKED))
        if obs is None or obs.state is State.UNKNOWN:
            findings.add(Finding(subject, "feed_observation_missing", Severity.UNKNOWN))
        elif obs.state is State.FAILED:
            findings.add(Finding(subject, "feed_failed", Severity.BLOCKED))
        else:
            if obs.input_mode is None:
                findings.add(Finding(subject, "observed_processor_input_unknown", Severity.UNKNOWN))
            else:
                check_mode(obs.input_mode, topo.processors[feed.processor].profile.input_mode, subject, findings)
            check_clock(obs.clock, plan.required_clock, subject, findings)
    for port, run in topo.runs.items():
        reading = runs.get(port)
        subject = ("run", *port)
        if reading is None or reading.state is State.UNKNOWN:
            findings.add(Finding(subject, "processor_output_observation_missing", Severity.UNKNOWN))
        elif reading.state is State.FAILED:
            findings.add(Finding(subject, "processor_output_dropped", Severity.BLOCKED))
        else:
            if reading.panel_timing is None:
                findings.add(Finding(subject, "observed_panel_scan_unknown", Severity.UNKNOWN))
            elif reading.panel_timing != topo.processors[run.processor].profile.panel_timing:
                findings.add(Finding(subject, "observed_panel_scan_refresh_or_depth_mismatch", Severity.BLOCKED))
            if reading.addresses is None:
                findings.add(Finding(subject, "cabinet_address_observation_missing", Severity.UNKNOWN))
            elif len(reading.addresses) != len(run.addresses) or set(reading.addresses) != set(run.addresses):
                findings.add(Finding(subject, "observed_cabinet_addressing_mismatch", Severity.BLOCKED))
    return findings


def diagnose(plan: Plan, snapshot: Snapshot) -> FaultReport:
    """Identify possible routes under the snapshot. An alternate candidate does not prove a switch occurred."""
    topo = Topology.from_plan(plan)
    report = estimate(plan)
    attached: dict[Subject, set[Finding]] = {}
    for item in _observe(topo, plan, snapshot) | set(report.findings):
        attached.setdefault(item.subject, set()).add(item)
    outcomes = []
    failed = {("domain", item) for item in snapshot.failed_domains}
    by_cabinet: dict[str, list[Path]] = {}
    for path in report.paths:
        by_cabinet.setdefault(path.cabinet, []).append(path)
    for cabinet in sorted(topo.cabinets):
        candidates = []
        unresolved = False
        reasons = set(attached.get(("cabinet", cabinet), ()))
        for path in by_cabinet.get(cabinet, ()):
            applicable = {item for subject in path.subjects for item in attached.get(subject, ())}
            applicable.update(Finding(domain, "failure_domain_down", Severity.BLOCKED)
                              for domain in failed & path.failure_domains)
            reasons.update(applicable)
            if any(item.severity is Severity.BLOCKED for item in applicable):
                continue
            if any(item.severity is Severity.UNKNOWN for item in applicable):
                unresolved = True
            else:
                candidates.append(path)
        # A known backup can be available while the primary has unknown status.
        candidate = candidates[0] if candidates else None
        if candidate is not None:
            status = CabinetStatus.PRIMARY if candidate.primary_run and candidate.primary_feed else CabinetStatus.BACKUP
        else:
            status = CabinetStatus.UNKNOWN if unresolved else CabinetStatus.DOWN
        outcomes.append(CabinetOutcome(cabinet, status, candidate, tuple(sorted(reasons))))
    return FaultReport(snapshot.reference, tuple(outcomes))
