"""Declared engineering inputs for an offline audiovisual digital twin."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
import re

from .led_types import Raster
from .lineage import text
from .signal_budget import LatencyStage, TimingBasis, nonnegative, positive
from .signal_types import Device, Equipment, PathHop, Port, Segment


def identifier(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", value) is None:
        raise ValueError("invalid_twin_identifier")


def bounded_int(value: int, maximum: int, *, minimum: int = 1) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("twin_value_out_of_range")


def names(values: tuple[str, ...], limit: int) -> None:
    if type(values) is not tuple or len(values) > limit:
        raise ValueError("twin_collection_limit")
    for value in values:
        identifier(value)
    if len(set(values)) != len(values):
        raise ValueError("duplicate_twin_identifier")


@dataclass(frozen=True)
class VideoLimits:
    max_width: int
    max_height: int
    max_refresh_hz: Fraction
    max_processing_pixels_s: Fraction | None = None
    native_raster: Raster | None = None

    def __post_init__(self) -> None:
        bounded_int(self.max_width, 32768)
        bounded_int(self.max_height, 32768)
        positive(self.max_refresh_hz)
        if self.max_processing_pixels_s is not None:
            positive(self.max_processing_pixels_s)
        if self.native_raster is not None and (type(self.native_raster) is not Raster or
                self.native_raster.width > self.max_width or self.native_raster.height > self.max_height):
            raise ValueError("twin_native_raster_exceeds_limits")


@dataclass(frozen=True)
class AudioLimits:
    max_channels: int
    max_sample_rate_hz: int

    def __post_init__(self) -> None:
        bounded_int(self.max_channels, 1024)
        bounded_int(self.max_sample_rate_hz, 1_000_000)


@dataclass(frozen=True)
class Throw:
    """One rectified fronto-parallel placement at a declared lens configuration."""

    distance_m: Fraction
    image_width_m: Fraction
    min_ratio: Fraction
    max_ratio: Fraction

    def __post_init__(self) -> None:
        for value in (self.distance_m, self.image_width_m, self.min_ratio, self.max_ratio):
            positive(value)
        if self.min_ratio > self.max_ratio:
            raise ValueError("invalid_throw_range")

    @property
    def required_ratio(self) -> Fraction:
        return positive(self.distance_m) / positive(self.image_width_m)


@dataclass(frozen=True)
class Component:
    device: Device
    requires: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    video: VideoLimits | None = None
    audio: AudioLimits | None = None
    throw: Throw | None = None
    fabric_bit_s: Fraction | None = None

    def __post_init__(self) -> None:
        identifier(self.device.id)
        names(self.requires, 16)
        names(self.domains, 16)
        if self.throw is not None and self.device.equipment is not Equipment.PROJECTOR:
            raise ValueError("throw_requires_projector")
        if self.fabric_bit_s is not None:
            if self.device.equipment is not Equipment.NETWORK:
                raise ValueError("fabric_requires_network_device")
            positive(self.fabric_bit_s)


@dataclass(frozen=True)
class Conversion:
    """Pin one assumed converter mode to its exact hop and endpoint declarations."""

    hop: str
    binding: str

    def __post_init__(self) -> None:
        identifier(self.hop)
        if type(self.binding) is not str or re.fullmatch(r"[0-9a-f]{64}", self.binding) is None:
            raise ValueError("invalid_simulated_conversion_binding")


@dataclass(frozen=True)
class HopTiming:
    hop: str
    stage: LatencyStage

    def __post_init__(self) -> None:
        identifier(self.hop)
        text(self.stage.label, limit=128)
        text(self.stage.provenance, limit=256)
        if self.stage.basis is TimingBasis.MEASURED:
            raise ValueError("twin_timing_accepts_ratings_and_estimates_only")


@dataclass(frozen=True)
class Route:
    id: str
    hops: tuple[str, ...]

    def __post_init__(self) -> None:
        identifier(self.id)
        names(self.hops, 24)
        if not self.hops:
            raise ValueError("empty_twin_route")


class Failover(StrEnum):
    AUTOMATIC = "assume_automatic"
    MANUAL = "operator_required"


@dataclass(frozen=True)
class Service:
    id: str
    target: str
    routes: tuple[Route, ...]
    requires: tuple[str, ...] = ()
    priority: int = 100
    failover: Failover = Failover.MANUAL
    latency_limit_ms: Fraction | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.target)
        names(self.requires, 12)
        names(tuple(route.id for route in self.routes), 6)
        if not self.routes or type(self.failover) is not Failover:
            raise ValueError("invalid_twin_service")
        bounded_int(self.priority, 9999, minimum=0)
        if self.latency_limit_ms is not None:
            positive(self.latency_limit_ms)


@dataclass(frozen=True)
class Twin:
    id: str
    components: tuple[Component, ...]
    ports: tuple[Port, ...]
    hops: tuple[PathHop, ...]
    services: tuple[Service, ...]
    segments: tuple[Segment, ...] = ()
    domains: tuple[str, ...] = ()
    conversions: tuple[Conversion, ...] = ()
    timing: tuple[HopTiming, ...] = ()

    def __post_init__(self) -> None:
        identifier(self.id)
        names(tuple(component.device.id for component in self.components), 48)
        names(tuple(port.id for port in self.ports), 160)
        names(tuple(hop.id for hop in self.hops), 160)
        names(tuple(service.id for service in self.services), 32)
        names(tuple(segment.id for segment in self.segments), 32)
        names(self.domains, 32)
        names(tuple(item.hop for item in self.conversions), 48)
        names(tuple(item.hop for item in self.timing), 160)
        if not self.components or not self.services:
            raise ValueError("twin_requires_components_and_services")


class FaultKind(StrEnum):
    DEVICE = "device"
    HOP = "hop"
    SEGMENT = "segment"
    DOMAIN = "domain"


@dataclass(frozen=True, order=True)
class Fault:
    kind: FaultKind
    id: str

    def __post_init__(self) -> None:
        if type(self.kind) is not FaultKind:
            raise ValueError("invalid_fault_kind")
        identifier(self.id)


@dataclass(frozen=True)
class Traffic:
    segment: str
    background_wire_bit_s: Fraction

    def __post_init__(self) -> None:
        identifier(self.segment)
        nonnegative(self.background_wire_bit_s)


@dataclass(frozen=True)
class Scenario:
    faults: tuple[Fault, ...] = ()
    traffic: tuple[Traffic, ...] = ()
    manual_switches: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if len(self.faults) > 24 or len(set(self.faults)) != len(self.faults):
            raise ValueError("invalid_twin_scenario_faults")
        names(tuple(item.segment for item in self.traffic), 32)
        names(self.manual_switches, 32)
