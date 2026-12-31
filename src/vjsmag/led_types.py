"""Declarative LED wall geometry, device profiles and signal paths."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from .lineage import text
from .signal_budget import Sampling, count, nonnegative, positive
from .signal_types import Clock, Connector


@dataclass(frozen=True)
class Raster:
    width: int
    height: int

    def __post_init__(self) -> None:
        count(self.width)
        count(self.height)

    @property
    def pixels(self) -> int:
        return self.width * self.height


@dataclass(frozen=True)
class Window:
    x: int
    y: int
    size: Raster

    def __post_init__(self) -> None:
        if type(self.x) is not int or type(self.y) is not int or min(self.x, self.y) < 0:
            raise ValueError("nonnegative_pixel_origin_required")

    def contains(self, other: "Window") -> bool:
        return (self.x <= other.x and self.y <= other.y
                and other.x + other.size.width <= self.x + self.size.width
                and other.y + other.size.height <= self.y + self.size.height)


@dataclass(frozen=True)
class DeviceRevision:
    manufacturer: str
    model: str
    hardware: str
    firmware: str | None

    def __post_init__(self) -> None:
        for value in (self.manufacturer, self.model, self.hardware):
            text(value, limit=96)
        if self.firmware is not None:
            text(self.firmware, limit=96)

    @property
    def version(self) -> str | None:
        if self.firmware is None:
            return None
        return f"{len(self.hardware)}:{self.hardware}/{self.firmware}"


@dataclass(frozen=True)
class Mode:
    """Progressive active raster and exact media-server output timing."""

    raster: Raster
    refresh_hz: Fraction
    bits_per_component: int
    sampling: Sampling

    def __post_init__(self) -> None:
        object.__setattr__(self, "refresh_hz", positive(self.refresh_hz))
        if self.bits_per_component not in (8, 10, 12, 16) or type(self.bits_per_component) is not int:
            raise ValueError("unsupported_component_depth")
        if type(self.sampling) is not Sampling:
            raise ValueError("unknown_chroma_sampling")
        if self.sampling in (Sampling.YUV_420, Sampling.YUV_422) and self.raster.width % 2:
            raise ValueError("chroma_requires_even_width")
        if self.sampling is Sampling.YUV_420 and self.raster.height % 2:
            raise ValueError("chroma_requires_even_height")


class EDIDOrigin(StrEnum):
    CAPTURED = "captured"
    FIXED_OVERRIDE = "fixed_override"
    SYNTHETIC = "synthetic"


@dataclass(frozen=True)
class EDID:
    """A decoded summary bound to an immutable capture or planned override."""

    reference: str
    origin: EDIDOrigin
    modes: tuple[Mode, ...]
    preferred: Mode | None

    def __post_init__(self) -> None:
        text(self.reference, limit=256)
        if type(self.origin) is not EDIDOrigin or not 1 <= len(self.modes) <= 64 or len(set(self.modes)) != len(self.modes):
            raise ValueError("invalid_edid_summary")
        if self.preferred is not None and self.preferred not in self.modes:
            raise ValueError("edid_preferred_mode_unadvertised")


@dataclass(frozen=True)
class PanelTiming:
    """Optical PWM refresh, multiplex denominator and programmed drive depth."""

    refresh_hz: Fraction
    scan_rows: int
    drive_bits: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "refresh_hz", positive(self.refresh_hz))
        count(self.scan_rows)
        count(self.drive_bits)


@dataclass(frozen=True)
class CabinetProfile:
    revision: DeviceRevision
    pitch_mm_x: Fraction | None
    pitch_mm_y: Fraction | None
    module: Raster
    modules: Raster
    timings: tuple[PanelTiming, ...] | None

    def __post_init__(self) -> None:
        for name in ("pitch_mm_x", "pitch_mm_y"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, positive(value))
        if self.timings is not None and (len(self.timings) > 64 or len(set(self.timings)) != len(self.timings)):
            raise ValueError("invalid_cabinet_timings")

    @property
    def raster(self) -> Raster:
        return Raster(self.module.width * self.modules.width, self.module.height * self.modules.height)


@dataclass(frozen=True)
class Cabinet:
    id: str
    profile: CabinetProfile
    x: int
    y: int

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        self.window

    @property
    def window(self) -> Window:
        return Window(self.x, self.y, self.profile.raster)


@dataclass(frozen=True)
class WireModel:
    """Explicit estimate factors for a single link, with a matching capacity basis."""

    timing_factor: Fraction
    coding_factor: Fraction
    packet_factor: Fraction
    fixed_bit_s: Fraction
    basis: str

    def __post_init__(self) -> None:
        for name in ("timing_factor", "coding_factor", "packet_factor"):
            factor = positive(getattr(self, name))
            if factor < 1:
                raise ValueError("overhead_factor_below_one")
            object.__setattr__(self, name, factor)
        object.__setattr__(self, "fixed_bit_s", nonnegative(self.fixed_bit_s))
        text(self.basis, limit=256)

    def wire_rate(self, payload_bit_s: Fraction) -> Fraction:
        return payload_bit_s * self.timing_factor * self.coding_factor * self.packet_factor + self.fixed_bit_s


@dataclass(frozen=True)
class ServerProfile:
    revision: DeviceRevision
    connector: Connector
    supported_modes: tuple[Mode, ...] | None
    max_wire_bit_s: Fraction | None
    wire_basis: str

    def __post_init__(self) -> None:
        if type(self.connector) is not Connector:
            raise ValueError("invalid_output_connector")
        text(self.wire_basis, limit=256)
        if self.supported_modes is not None and (len(self.supported_modes) > 64
                                                  or len(set(self.supported_modes)) != len(self.supported_modes)):
            raise ValueError("invalid_output_modes")
        if self.max_wire_bit_s is not None:
            object.__setattr__(self, "max_wire_bit_s", positive(self.max_wire_bit_s))


@dataclass(frozen=True)
class ServerOutput:
    id: str
    failure_domain: str
    profile: ServerProfile
    timing: Mode
    clock: Clock | None

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        text(self.failure_domain, limit=128)


@dataclass(frozen=True)
class PortLimit:
    max_pixels: int | None
    max_cabinets: int | None
    max_wire_bit_s: Fraction | None
    wire_basis: str

    def __post_init__(self) -> None:
        text(self.wire_basis, limit=256)
        for limit in (self.max_pixels, self.max_cabinets):
            if limit is not None:
                count(limit)
        if self.max_wire_bit_s is not None:
            object.__setattr__(self, "max_wire_bit_s", positive(self.max_wire_bit_s))


@dataclass(frozen=True)
class InputPort:
    id: str
    connector: Connector
    max_wire_bit_s: Fraction | None
    wire_basis: str

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        text(self.wire_basis, limit=256)
        if type(self.connector) is not Connector:
            raise ValueError("invalid_input_connector")
        if self.max_wire_bit_s is not None:
            object.__setattr__(self, "max_wire_bit_s", positive(self.max_wire_bit_s))


@dataclass(frozen=True)
class ProcessorPort:
    id: str
    connector: Connector
    transport: str
    limits: PortLimit

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        text(self.transport, limit=128)
        if type(self.connector) is not Connector:
            raise ValueError("invalid_processor_port_connector")


@dataclass(frozen=True)
class ProcessorProfile:
    """Rated limits for one exact input mode, panel timing and output signal model."""

    revision: DeviceRevision
    input_mode: Mode
    panel_timing: PanelTiming
    panel_transfer: Mode
    max_canvas: Raster | None
    max_mapped_pixels: int | None
    inputs: tuple[InputPort, ...]
    outputs: tuple[ProcessorPort, ...]

    def __post_init__(self) -> None:
        if self.max_mapped_pixels is not None:
            count(self.max_mapped_pixels)
        for ports in ([port.id for port in self.inputs], [port.id for port in self.outputs]):
            if not 1 <= len(ports) <= 64 or len(set(ports)) != len(ports):
                raise ValueError("invalid_processor_port_inventory")
        if self.panel_transfer.raster != self.input_mode.raster:
            raise ValueError("scaling_or_cropping_unsupported")
        if self.panel_transfer.refresh_hz != self.input_mode.refresh_hz:
            raise ValueError("frame_rate_conversion_unsupported")


@dataclass(frozen=True)
class Processor:
    id: str
    failure_domain: str
    profile: ProcessorProfile
    window: Window
    clock: Clock | None

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        text(self.failure_domain, limit=128)


class Role(StrEnum):
    PRIMARY = "primary"
    BACKUP = "backup"


@dataclass(frozen=True)
class Feed:
    id: str
    failure_domain: str
    server_output: str
    processor: str
    input_port: str
    priority: Role
    edid: EDID | None
    wire: WireModel

    def __post_init__(self) -> None:
        for value in (self.id, self.failure_domain, self.server_output, self.processor, self.input_port):
            text(value, limit=128)
        if type(self.priority) is not Role:
            raise ValueError("invalid_feed_priority")


@dataclass(frozen=True)
class Address:
    slot: int
    cabinet: str

    def __post_init__(self) -> None:
        count(self.slot)
        text(self.cabinet, limit=128)


@dataclass(frozen=True)
class Run:
    processor: str
    output_port: str
    failure_domain: str
    role: Role
    wire: WireModel
    addresses: tuple[Address, ...]

    def __post_init__(self) -> None:
        for value in (self.processor, self.output_port, self.failure_domain):
            text(value, limit=128)
        if type(self.role) is not Role or not 1 <= len(self.addresses) <= 1024:
            raise ValueError("invalid_run")

    @property
    def key(self) -> tuple[str, str]:
        return self.processor, self.output_port


@dataclass(frozen=True)
class Plan:
    canvas: Raster
    cabinets: tuple[Cabinet, ...]
    outputs: tuple[ServerOutput, ...]
    processors: tuple[Processor, ...]
    feeds: tuple[Feed, ...]
    runs: tuple[Run, ...]
    required_clock: Clock | None = None
    clock_failure_domain: str | None = None

    def __post_init__(self) -> None:
        for records, limit in ((self.cabinets, 1024), (self.outputs, 64), (self.processors, 32), (self.feeds, 64)):
            if not 1 <= len(records) <= limit or len({item.id for item in records}) != len(records):
                raise ValueError("invalid_topology_inventory")
        if not 1 <= len(self.runs) <= 128 or len({item.key for item in self.runs}) != len(self.runs):
            raise ValueError("invalid_run_inventory")
        if self.required_clock is not None and (not self.required_clock.described or self.required_clock.domain is None):
            raise ValueError("shared_clock_reference_required")
        if self.clock_failure_domain is not None:
            text(self.clock_failure_domain, limit=128)
            if self.required_clock is None:
                raise ValueError("clock_failure_domain_requires_reference")
