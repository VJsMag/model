"""Typed declarations for equipment, logical ports, formats and directed hops."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from fractions import Fraction
from urllib.parse import urlsplit

from .lineage import text
from .signal_budget import Sampling, bandwidth_budget, count, positive


class Direction(StrEnum):
    IN = "in"
    OUT = "out"


class Essence(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    CONTROL = "control"
    SYNC = "synchronization"
    TIMECODE = "timecode"
    ANCILLARY = "ancillary"


class Connector(StrEnum):
    HDMI = "hdmi"
    DISPLAYPORT = "displayport"
    BNC = "bnc"
    RJ45 = "rj45"
    SFP = "sfp"
    VIRTUAL = "virtual"
    USB = "usb"
    DIN5 = "din5"
    XLR3 = "xlr3"
    XLR5 = "xlr5"
    TRS = "trs"


class Transport(StrEnum):
    TMDS = "tmds"
    FRL = "frl"
    SDI_COAX = "sdi_coax"
    DP_MAIN_LINK = "displayport_main_link"
    IP = "ip"
    MIDI_SERIAL = "midi_serial"
    USB_MIDI = "usb_midi"
    ANALOG = "analog"
    RS485 = "rs485"


class Protocol(StrEnum):
    HDMI = "hdmi"
    SDI = "sdi"
    DISPLAYPORT = "displayport"
    NDI = "ndi"
    ST2110 = "smpte_st_2110"
    AES67 = "aes67"
    DANTE = "dante"
    MIDI = "midi"
    OSC = "osc"
    LTC = "ltc"
    MTC = "mtc"
    PTP = "ptp"
    ARTNET = "art_net"
    SACN = "sacn"
    DMX = "dmx512"
    GENLOCK = "genlock"


class Equipment(StrEnum):
    SERVER = "server"
    GPU = "gpu"
    CAMERA = "camera"
    CAPTURE = "capture"
    MIXER = "mixer"
    PROJECTOR = "projector"
    OPTICS = "optics"
    LED_WALL = "led_wall"
    LED_PROCESSOR = "led_processor"
    MIDI_CONTROLLER = "midi_controller"
    AUDIO_INTERFACE = "audio_interface"
    SYNC_GENERATOR = "sync_generator"
    NETWORK = "network"
    DISTRIBUTION = "distribution"
    CONVERTER = "converter"


class ClockMethod(StrEnum):
    FREE = "free_running"
    EMBEDDED = "embedded"
    GENLOCK = "genlock"
    PTP = "ptp"
    WORD = "word_clock"


@dataclass(frozen=True)
class Clock:
    method: ClockMethod
    domain: str | None = None
    profile: str | None = None
    rate_hz: Fraction | None = None

    def __post_init__(self) -> None:
        if type(self.method) is not ClockMethod:
            raise ValueError("invalid_clock_method")
        for value in (self.domain, self.profile):
            if value is not None:
                text(value, limit=128)
        if self.rate_hz is not None:
            object.__setattr__(self, "rate_hz", positive(self.rate_hz))
        if self.method is ClockMethod.FREE and any(value is not None for value in (self.domain, self.profile, self.rate_hz)):
            raise ValueError("free_running_clock_has_no_shared_reference")

    @property
    def described(self) -> bool:
        if self.method is ClockMethod.FREE:
            return True
        return bool(self.domain and self.profile and (self.method is not ClockMethod.GENLOCK or self.rate_hz is not None))


@dataclass(frozen=True)
class Device:
    id: str
    model: str
    equipment: Equipment
    firmware: str | None
    manufacturer_url: str | None = None
    availability: str | None = None
    eol_on: date | None = None

    def __post_init__(self) -> None:
        for value in (self.id, self.model, self.firmware, self.availability):
            if value is not None:
                text(value, limit=128)
        if not self.id or not self.model or type(self.equipment) is not Equipment:
            raise ValueError("invalid_device")
        if self.eol_on is not None and type(self.eol_on) is not date:
            raise ValueError("invalid_eol_date")
        if self.manufacturer_url is not None:
            text(self.manufacturer_url)
            url = urlsplit(self.manufacturer_url)
            if url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None:
                raise ValueError("manufacturer_https_reference_required")


class Scan(StrEnum):
    PROGRESSIVE = "progressive"
    INTERLACED = "interlaced"


@dataclass(frozen=True)
class Video:
    width: int
    height: int
    fps: Fraction
    refresh_hz: Fraction | None
    scan: Scan
    codec: str
    sampling: Sampling
    bit_depth: int
    primaries: str
    transfer: str
    matrix: str
    range: str
    container: str | None = None

    def __post_init__(self) -> None:
        for value in (self.width, self.height, self.bit_depth):
            count(value)
        object.__setattr__(self, "fps", positive(self.fps))
        if self.refresh_hz is not None:
            object.__setattr__(self, "refresh_hz", positive(self.refresh_hz))
        if type(self.scan) is not Scan or type(self.sampling) is not Sampling:
            raise ValueError("invalid_video_format")
        for label in (self.codec, self.primaries, self.transfer, self.matrix, self.range):
            text(label, limit=128)
        if self.container is not None:
            text(self.container, limit=128)


@dataclass(frozen=True)
class Audio:
    sample_rate_hz: int
    channels: int
    bit_depth: int
    codec: str
    container: str | None = None

    def __post_init__(self) -> None:
        for value in (self.sample_rate_hz, self.channels, self.bit_depth):
            count(value)
        text(self.codec, limit=128)
        if self.container is not None:
            text(self.container, limit=128)


@dataclass(frozen=True)
class Data:
    layout: str
    rate: Fraction | None = None

    def __post_init__(self) -> None:
        text(self.layout, limit=128)
        if self.rate is not None:
            object.__setattr__(self, "rate", positive(self.rate))


type Format = Video | Audio | Data


@dataclass(frozen=True)
class Port:
    """An exact logical signal on a device port. Separate mixed essences into separate records."""

    id: str
    device: str
    direction: Direction
    essence: Essence
    protocol: Protocol | None
    revision: str | None
    profile: str | None
    connector: Connector | None
    transport: Transport | None
    format: Format | None
    clock: Clock | None = None

    def __post_init__(self) -> None:
        for value in (self.id, self.device):
            text(value, limit=128)
        for optional_label in (self.revision, self.profile):
            if optional_label is not None:
                text(optional_label, limit=128)
        for value, expected in ((self.direction, Direction), (self.essence, Essence)):
            if type(value) is not expected:
                raise ValueError("invalid_port_type")
        for optional, kind in ((self.protocol, Protocol), (self.connector, Connector),
                               (self.transport, Transport), (self.clock, Clock)):
            if optional is not None and type(optional) is not kind:
                raise ValueError("invalid_port_type")
        format_type = {Essence.VIDEO: Video, Essence.AUDIO: Audio}.get(self.essence, Data)
        if self.format is not None and type(self.format) is not format_type:
            raise ValueError("signal_format_does_not_match_essence")


class HopKind(StrEnum):
    LINK = "link"
    PASSTHROUGH = "passthrough"
    CONVERSION = "conversion"


@dataclass(frozen=True)
class PathHop:
    id: str
    source: str
    sink: str
    kind: HopKind = HopKind.LINK
    segment: str | None = None
    wire_bit_s: Fraction | None = None
    medium: str | None = None
    capacity_wire_bit_s: Fraction | None = None

    def __post_init__(self) -> None:
        for value in (self.id, self.source, self.sink):
            text(value, limit=128)
        if type(self.kind) is not HopKind:
            raise ValueError("invalid_hop_kind")
        if self.segment is not None:
            text(self.segment, limit=128)
        if self.wire_bit_s is not None:
            object.__setattr__(self, "wire_bit_s", positive(self.wire_bit_s))
        if self.capacity_wire_bit_s is not None:
            object.__setattr__(self, "capacity_wire_bit_s", positive(self.capacity_wire_bit_s))
        if self.medium is not None:
            text(self.medium, limit=256)
        if self.kind is not HopKind.LINK and any(
            value is not None for value in (self.segment, self.wire_bit_s, self.medium, self.capacity_wire_bit_s)
        ):
            raise ValueError("internal_transfer_does_not_reserve_shared_link_capacity")
        if self.segment is not None and self.capacity_wire_bit_s is not None:
            raise ValueError("capacity_is_specified_on_shared_segment")


@dataclass(frozen=True)
class Segment:
    id: str
    capacity_wire_bit_s: Fraction
    target_fraction: Fraction
    background_wire_bit_s: Fraction | None = None
    performance_required: bool = True

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        bandwidth_budget((), self.capacity_wire_bit_s, self.target_fraction, self.background_wire_bit_s)
        if type(self.performance_required) is not bool:
            raise ValueError("invalid_performance_requirement")
