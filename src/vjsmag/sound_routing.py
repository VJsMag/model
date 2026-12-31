"""Declarative audio routing, callback timing and OSC values without device adapters."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import ceil
import re

from .lineage import RevisionKey, text
from .signal_budget import LatencyBudget, LatencyStage, TimingBasis, latency_budget, nonnegative
from .signal_types import Protocol
from .sound_dsp import MAX_SAMPLES, Analysis, sample_rate, sample_value, validate_samples


class InputKind(StrEnum):
    MICROPHONE = "microphone"
    INTERFACE_LINE = "interface_line"
    SOFTWARE_LOOPBACK = "software_loopback"
    SYNTHETIC = "synthetic"


@dataclass(frozen=True)
class InputRoute:
    interface: RevisionKey
    input_label: str
    kind: InputKind
    channel_index: int
    sample_rate_hz: int | None
    channels: int | None
    clock: str | None

    def __post_init__(self) -> None:
        text(self.input_label, limit=128)
        if type(self.interface) is not RevisionKey or type(self.kind) is not InputKind:
            raise ValueError("explicit_input_route_required")
        if type(self.channel_index) is not int or not 0 <= self.channel_index < 32:
            raise ValueError("invalid_zero_based_channel_index")
        if self.sample_rate_hz is not None:
            sample_rate(self.sample_rate_hz)
        if self.channels is not None and (type(self.channels) is not int or not 1 <= self.channels <= 32):
            raise ValueError("invalid_input_channel_inventory")
        if self.clock is not None:
            text(self.clock, limit=128)


@dataclass(frozen=True)
class RouteAssessment:
    status: str
    reasons: tuple[str, ...]


def assess_route(route: InputRoute, config: Analysis, *, clock: str) -> RouteAssessment:
    text(clock, limit=128)
    reasons = []
    if route.sample_rate_hz is None or route.channels is None or route.clock is None:
        reasons.append("input_metadata_missing")
    if route.sample_rate_hz is not None and route.sample_rate_hz != config.rate_hz:
        reasons.append("sample_rate_conversion_required")
    if route.channels is not None and route.channel_index >= route.channels:
        reasons.append("channel_outside_interface_inventory")
    if route.clock is not None and route.clock != clock:
        reasons.append("clock_domain_alignment_required")
    if any(item != "input_metadata_missing" for item in reasons):
        status = "incompatible_as_declared"
    else:
        status = "input_unverified" if reasons else "declared_route_matches"
    return RouteAssessment(status, tuple(reasons))


@dataclass(frozen=True)
class PCMBlock:
    """Caller-supplied interleaved scalars on a named sample clock."""

    interface: RevisionKey
    input_label: str
    rate_hz: int
    channels: int
    clock: str
    first_sample: int
    interleaved: tuple[float, ...]

    def __post_init__(self) -> None:
        if type(self.interface) is not RevisionKey:
            raise ValueError("explicit_block_input_revision_required")
        for value in (self.input_label, self.clock):
            text(value, limit=128)
        sample_rate(self.rate_hz)
        if (type(self.channels) is not int or not 1 <= self.channels <= 32 or type(self.first_sample) is not int
                or not 0 <= self.first_sample <= 1_000_000_000):
            raise ValueError("invalid_pcm_block_position_or_channels")
        validate_samples(self.interleaved)
        if not self.interleaved or len(self.interleaved) % self.channels:
            raise ValueError("incomplete_interleaved_sample_frames")


@dataclass(frozen=True)
class MonoBlock:
    first_sample: int
    rate_hz: int
    clock: str
    samples: tuple[float, ...]


def select_channel(block: PCMBlock, route: InputRoute, config: Analysis, *, clock: str) -> MonoBlock:
    """Select exactly one declared channel. No auto-resampling, summing or gain."""
    if assess_route(route, config, clock=clock).status != "declared_route_matches":
        raise ValueError("unresolved_audio_route")
    if ((block.interface, block.input_label, block.rate_hz, block.channels, block.clock)
            != (route.interface, route.input_label, route.sample_rate_hz, route.channels, route.clock)):
        raise ValueError("pcm_block_does_not_match_exact_route")
    return MonoBlock(block.first_sample, block.rate_hz, block.clock, block.interleaved[route.channel_index::block.channels])


@dataclass(frozen=True)
class Buffer:
    frames: int
    origin_sample: int = 0

    def __post_init__(self) -> None:
        if (type(self.frames) is not int or not 1 <= self.frames <= 8192
                or type(self.origin_sample) is not int or not 0 <= self.origin_sample <= 1_000_000_000):
            raise ValueError("invalid_callback_buffer_or_origin")


@dataclass(frozen=True)
class WindowTiming:
    clock: str
    centre_sample: Fraction
    last_boundary_sample: int
    callback_boundary_sample: int
    sample_rate_hz: int

    @property
    def centre_to_end_s(self) -> Fraction:
        return (self.last_boundary_sample - self.centre_sample) / self.sample_rate_hz

    @property
    def callback_wait_s(self) -> Fraction:
        return Fraction(self.callback_boundary_sample - self.last_boundary_sample, self.sample_rate_hz)


def window_timing(config: Analysis, buffer: Buffer, first_sample: int, *, clock: str) -> WindowTiming:
    text(clock, limit=128)
    if type(first_sample) is not int or not buffer.origin_sample <= first_sample <= 1_000_000_000:
        raise ValueError("analysis_window_outside_callback_clock")
    end = first_sample + config.window_frames
    callback = buffer.origin_sample + ceil(Fraction(end - buffer.origin_sample, buffer.frames)) * buffer.frames
    return WindowTiming(clock, Fraction(first_sample + end, 2), end, callback, config.rate_hz)


@dataclass(frozen=True)
class PathStages:
    input_device: LatencyStage | None = None
    computation: LatencyStage | None = None
    control_delivery: LatencyStage | None = None
    presentation: LatencyStage | None = None


def reaction_budget(window: WindowTiming, stages: PathStages, *, target_ms: Fraction) -> LatencyBudget:
    """Add non-overlapping centre, callback and supplied path stages. Unknown stages stay incomplete."""
    missing = TimingBasis.ESTIMATED
    parts = (
        stages.input_device or LatencyStage("input device", None, missing, "input device timing unmeasured"),
        LatencyStage("analysis centre to end", window.centre_to_end_s, missing, "analysis sample indices"),
        LatencyStage("callback grid wait", window.callback_wait_s, missing, "declared block grid"),
        stages.computation or LatencyStage("computation", None, missing, "computation timing unmeasured"),
        stages.control_delivery or LatencyStage("control delivery", None, missing, "control delivery timing unmeasured"),
        stages.presentation or LatencyStage("render and display", None, missing, "presentation timing unmeasured"),
    )
    return latency_budget(parts, target_ms)


def _osc_address(value: str) -> None:
    text(value, limit=128)
    if not re.fullmatch(r"(?:/[a-zA-Z0-9][a-zA-Z0-9_-]*)+", value):
        raise ValueError("literal_osc_address_required")


@dataclass(frozen=True)
class OscValue:
    address: str
    clock: str
    timestamp_s: Fraction
    value: float

    def __post_init__(self) -> None:
        _osc_address(self.address)
        text(self.clock, limit=128)
        object.__setattr__(self, "timestamp_s", nonnegative(self.timestamp_s))
        sample_value(self.value)


@dataclass(frozen=True)
class OscControl:
    address: str
    clock: str
    low: float
    high: float

    @property
    def protocol(self) -> Protocol:
        return Protocol.OSC

    def __post_init__(self) -> None:
        _osc_address(self.address)
        text(self.clock, limit=128)
        sample_value(self.low)
        sample_value(self.high)
        if self.low >= self.high:
            raise ValueError("osc_range_requires_positive_span")

    def normalize(self, message: OscValue) -> "OscLevel":
        if message.address != self.address or message.clock != self.clock:
            raise ValueError("osc_address_or_clock_does_not_match_mapping")
        fraction = (message.value - self.low) / (self.high - self.low)
        return OscLevel(message.clock, message.timestamp_s, min(1., max(0., fraction)), not 0 <= fraction <= 1)


@dataclass(frozen=True)
class OscLevel:
    clock: str
    timestamp_s: Fraction
    normalized: float
    clipped: bool

    def __post_init__(self) -> None:
        text(self.clock, limit=128)
        object.__setattr__(self, "timestamp_s", nonnegative(self.timestamp_s))
        sample_value(self.normalized)
        if not 0 <= self.normalized <= 1 or type(self.clipped) is not bool:
            raise ValueError("invalid_normalized_osc_level")


def bounded_mono(block: MonoBlock) -> None:
    if (type(block.first_sample) is not int or not 0 <= block.first_sample <= 1_000_000_000
            or len(block.samples) > MAX_SAMPLES):
        raise ValueError("invalid_mono_block_extent")
    sample_rate(block.rate_hz)
    text(block.clock, limit=128)
    validate_samples(block.samples)
