"""Versioned show paperwork, workflow checkpoints and specialist boundaries."""

from dataclasses import dataclass
from enum import StrEnum
import re

from .lineage import RevisionKey, text
from .signal_types import Direction
from .signals import SignalGraph


def identifier(value: str) -> None:
    if type(value) is not str or len(value) > 96 or not re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", value):
        raise ValueError("invalid_operations_identifier")


def duration_ms(value: int, *, maximum: int = 86_400_000) -> None:
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("invalid_operations_milliseconds")


def identifiers(values: tuple[str, ...], *, required: bool = False) -> None:
    if type(values) is not tuple or len(values) > 128 or required and not values:
        raise ValueError("invalid_operations_identifiers")
    for value in values:
        identifier(value)
    if len(set(values)) != len(values):
        raise ValueError("duplicate_operations_identifier")


class Phase(StrEnum):
    LOAD_IN = "load_in"
    SIGNAL_CHECK = "signal_check"
    REHEARSAL = "rehearsal"
    SHOW = "show"
    CHANGEOVER = "changeover"
    HANDOFF = "handoff"


class Role(StrEnum):
    VIDEO = "video_operator"
    AUDIO = "audio_operator"
    NETWORK = "network_owner"
    SHOW_CALLER = "show_caller"
    ACCESSIBILITY = "accessibility_lead"
    VENUE = "venue_duty_manager"


class Specialist(StrEnum):
    ELECTRICAL = "licensed_electrical_professional"
    STRUCTURAL = "qualified_structural_engineer"
    RIGGING = "qualified_rigging_professional"
    LASER = "qualified_laser_safety_professional"


@dataclass(frozen=True)
class BuildPin:
    device: str
    component: str
    version: str

    def __post_init__(self) -> None:
        identifier(self.device)
        identifier(self.component)
        text(self.version, limit=128)
        if self.version.strip().casefold() in {"unknown", "latest", "current", "*", "tbd"}:
            raise ValueError("specific_operations_version_required")


@dataclass(frozen=True)
class Patch:
    id: str
    hops: tuple[str, ...]
    expected_bus: str
    failure_domains: tuple[str, ...]

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.expected_bus)
        identifiers(self.hops, required=True)
        identifiers(self.failure_domains)


@dataclass(frozen=True)
class IOEntry:
    label: str
    patch: str
    source_port: str
    sink_port: str
    owner: Role
    available_from_ms: int
    release_by_ms: int
    accessibility: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for value in (self.label, self.patch, self.source_port, self.sink_port):
            identifier(value)
        if type(self.owner) is not Role:
            raise ValueError("invalid_operations_owner")
        duration_ms(self.available_from_ms)
        duration_ms(self.release_by_ms)
        if self.available_from_ms >= self.release_by_ms:
            raise ValueError("invalid_operations_io_window")
        identifiers(self.accessibility)


@dataclass(frozen=True)
class Cue:
    id: str
    at_ms: int
    phase: Phase
    owner: Role
    io: tuple[str, ...]
    call: str
    checkpoint: str
    hold_if: str

    def __post_init__(self) -> None:
        identifier(self.id)
        duration_ms(self.at_ms)
        if self.phase not in {Phase.REHEARSAL, Phase.SHOW, Phase.CHANGEOVER} or type(self.phase) is not Phase:
            raise ValueError("invalid_operations_cue_phase")
        if type(self.owner) is not Role:
            raise ValueError("invalid_operations_owner")
        identifiers(self.io, required=True)
        for value in (self.call, self.checkpoint, self.hold_if):
            text(value, limit=384)


@dataclass(frozen=True)
class WorkflowTask:
    id: str
    phase: Phase
    owner: Role
    action: str
    checkpoint: str
    stop_if: str
    dependencies: tuple[str, ...] = ()
    specialist: Specialist | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        if type(self.phase) is not Phase or type(self.owner) is not Role:
            raise ValueError("invalid_operations_task_assignment")
        if self.specialist is not None and type(self.specialist) is not Specialist:
            raise ValueError("invalid_operations_specialist")
        for value in (self.action, self.checkpoint, self.stop_if):
            text(value, limit=384)
        identifiers(self.dependencies)


@dataclass(frozen=True)
class Rider:
    title: str
    venue_requirements: tuple[str, ...]
    accessibility_requirements: tuple[str, ...]
    changeover_ms: int

    def __post_init__(self) -> None:
        text(self.title, limit=128)
        for group in (self.venue_requirements, self.accessibility_requirements):
            if type(group) is not tuple or not 1 <= len(group) <= 32:
                raise ValueError("invalid_operations_rider_requirements")
            for item in group:
                text(item, limit=384)
        duration_ms(self.changeover_ms)


@dataclass(frozen=True)
class PowerEntry:
    """An AV inventory nameplate entry carried to the venue specialist."""

    device: str
    nameplate_watts: int | None
    reference: str | None

    def __post_init__(self) -> None:
        identifier(self.device)
        if self.nameplate_watts is not None:
            if type(self.nameplate_watts) is not int or not 1 <= self.nameplate_watts <= 1_000_000 or self.reference is None:
                raise ValueError("nameplate_watts_require_reference")
        if self.reference is not None:
            text(self.reference, limit=256)


@dataclass(frozen=True)
class PowerHandoff:
    known_nameplate_watts: int
    complete_inventory_watts: int | None
    unknown_devices: tuple[str, ...]
    referral: Specialist = Specialist.ELECTRICAL


@dataclass(frozen=True)
class Redundancy:
    primary: str
    standby: str
    required_monitors: tuple[str, ...]
    max_age_ms: int

    def __post_init__(self) -> None:
        identifier(self.primary)
        identifier(self.standby)
        if self.primary == self.standby:
            raise ValueError("standby_must_be_separate_patch")
        identifiers(self.required_monitors, required=True)
        duration_ms(self.max_age_ms, maximum=300_000)
        if not self.max_age_ms:
            raise ValueError("standby_freshness_required")


@dataclass(frozen=True)
class Monitor:
    id: str
    patch: str
    owner: Role
    where: str
    checkpoint: str

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.patch)
        if type(self.owner) is not Role:
            raise ValueError("invalid_operations_owner")
        text(self.where, limit=256)
        text(self.checkpoint, limit=384)


def _unique(values: tuple[str, ...]) -> bool:
    return len(values) == len(set(values))


@dataclass(frozen=True)
class OperationsPlan:
    revision: RevisionKey
    rider: Rider
    builds: tuple[BuildPin, ...]
    patches: tuple[Patch, ...]
    io: tuple[IOEntry, ...]
    cues: tuple[Cue, ...]
    tasks: tuple[WorkflowTask, ...]
    monitors: tuple[Monitor, ...]
    redundancy: tuple[Redundancy, ...]
    power: tuple[PowerEntry, ...]

    def __post_init__(self) -> None:
        if type(self.revision) is not RevisionKey or type(self.rider) is not Rider:
            raise ValueError("invalid_operations_plan")
        groups = (
            (self.builds, BuildPin), (self.patches, Patch), (self.io, IOEntry), (self.cues, Cue),
            (self.tasks, WorkflowTask), (self.monitors, Monitor), (self.redundancy, Redundancy), (self.power, PowerEntry),
        )
        for rows, kind in groups:
            if type(rows) is not tuple or len(rows) > 128 or any(type(row) is not kind for row in rows):
                raise ValueError("invalid_operations_plan_rows")
        if not self.builds or not self.patches or not self.io or not self.cues or not self.tasks:
            raise ValueError("incomplete_operations_plan")
        if len({(build.device, build.component) for build in self.builds}) != len(self.builds):
            raise ValueError("duplicate_operations_build")
        if not all(_unique(keys) for keys in (
            tuple(patch.id for patch in self.patches), tuple(entry.label for entry in self.io),
            tuple(cue.id for cue in self.cues), tuple(task.id for task in self.tasks),
            tuple(monitor.id for monitor in self.monitors), tuple(item.primary for item in self.redundancy),
            tuple(entry.device for entry in self.power),
        )):
            raise ValueError("duplicate_operations_record")
        patches = {patch.id for patch in self.patches}
        io = {entry.label: entry for entry in self.io}
        monitors = {monitor.id: monitor for monitor in self.monitors}
        if any(entry.patch not in patches for entry in self.io) or any(entry.patch not in patches for entry in self.monitors):
            raise ValueError("unknown_operations_patch")
        if any(left.at_ms > right.at_ms for left, right in zip(self.cues, self.cues[1:])):
            raise ValueError("operations_cues_must_be_chronological")
        if any(io[label].available_from_ms > cue.at_ms or cue.at_ms >= io[label].release_by_ms
               for cue in self.cues for label in cue.io if label in io) or any(
                   set(cue.io) - io.keys() for cue in self.cues
               ):
            raise ValueError("cue_outside_scheduled_io")
        passed: set[str] = set()
        for task in self.tasks:
            if set(task.dependencies) - passed:
                raise ValueError("task_dependency_must_precede_task")
            passed.add(task.id)
        for item in self.redundancy:
            if {item.primary, item.standby} - patches or any(
                key not in monitors or monitors[key].patch != item.standby for key in item.required_monitors
            ):
                raise ValueError("invalid_operations_standby_monitors")

    def power_handoff(self) -> PowerHandoff:
        known = sum(entry.nameplate_watts for entry in self.power if entry.nameplate_watts is not None)
        unknown = tuple(sorted(({build.device for build in self.builds} - {row.device for row in self.power})
                               | {row.device for row in self.power if row.nameplate_watts is None}))
        return PowerHandoff(known, None if unknown else known, unknown)


def bind_patches(plan: OperationsPlan, graph: SignalGraph) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Bind the plan to exact directed paths and verify the I/O schedule endpoints."""
    paths = {patch.id: graph.path_ports(patch.hops) for patch in plan.patches}
    firmware = {build.device: build.version for build in plan.builds if build.component == "firmware"}
    devices = {port.device for path in paths.values() for port in path}
    if any((revision := graph.device(device).firmware) is None or firmware.get(device) != revision for device in devices):
        raise ValueError("operations_firmware_baseline_incomplete")
    for path in paths.values():
        if (path[0].direction is not Direction.OUT or path[-1].direction is not Direction.IN
                or len({port.essence for port in path}) != 1):
            raise ValueError("operations_patch_requires_consistent_signal")
    for entry in plan.io:
        path = paths[entry.patch]
        if (entry.source_port, entry.sink_port) != (path[0].id, path[-1].id):
            raise ValueError("operations_io_endpoint_mismatch")
    for item in plan.redundancy:
        primary, standby = paths[item.primary], paths[item.standby]
        if primary[-1].essence is not standby[-1].essence or primary[-1].format != standby[-1].format:
            raise ValueError("operations_standby_output_mismatch")
        primary_services = {service for entry in plan.io if entry.patch == item.primary for service in entry.accessibility}
        standby_services = {service for entry in plan.io if entry.patch == item.standby for service in entry.accessibility}
        if primary_services - standby_services:
            raise ValueError("operations_standby_accessibility_gap")
    return tuple(sorted((patch.id, tuple(graph.hop_binding(hop) for hop in patch.hops)) for patch in plan.patches))
