"""Exact-rational planning calculations for audiovisual bandwidth and latency."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction


def nonnegative(value: int | Fraction) -> Fraction:
    if type(value) not in (int, Fraction) or value < 0:
        raise ValueError("nonnegative_exact_quantity_required")
    return Fraction(value)


def positive(value: int | Fraction) -> Fraction:
    exact = nonnegative(value)
    if not exact:
        raise ValueError("positive_quantity_required")
    return exact


def count(value: int) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("positive_integer_required")
    return value


class Sampling(StrEnum):
    RGB = "rgb"
    YUV_444 = "yuv_444"
    YUV_422 = "yuv_422"
    YUV_420 = "yuv_420"


_COMPONENTS = {Sampling.RGB: Fraction(3), Sampling.YUV_444: Fraction(3),
               Sampling.YUV_422: Fraction(2), Sampling.YUV_420: Fraction(3, 2)}


@dataclass(frozen=True)
class Calculation:
    value: Fraction
    unit: str
    assumptions: tuple[str, ...]


def video_payload(width: int, height: int, fps: Fraction, depth: int, sampling: Sampling) -> Calculation:
    """Active pixels at the content frame rate, including average chroma samples."""
    if type(sampling) is not Sampling:
        raise ValueError("unknown_chroma_sampling")
    rate = count(width) * count(height) * positive(fps) * count(depth) * _COMPONENTS[sampling]
    return Calculation(rate, "bit/s", (
        "Uncompressed active picture at the supplied frame rate and sample depth.",
        "Excludes blanking, audio, padding, link coding, packetization and compression.",
    ))


def pcm_payload(sample_rate_hz: int, channels: int, bits_per_sample: int) -> Calculation:
    return Calculation(Fraction(count(sample_rate_hz) * count(channels) * count(bits_per_sample)), "bit/s", (
        "Packed uncompressed PCM at the supplied sample rate and channel count.",
        "Excludes packetization, padding, embedded metadata and sample-word alignment.",
    ))


def packetized(payload_bit_s: int | Fraction, payload_bytes: int, overhead_bytes: int) -> Calculation:
    overhead = nonnegative(overhead_bytes)
    if type(overhead_bytes) is not int:
        raise ValueError("integer_packet_overhead_required")
    rate = nonnegative(payload_bit_s) * (1 + overhead / count(payload_bytes))
    return Calculation(rate, "bit/s", (
        "Steady stream of equally filled packets with the supplied per-packet overhead.",
        "Use overhead for the exact link layer and headers being budgeted.",
        "Excludes retransmission, bursts, competing traffic and unspecified overhead.",
    ))


def serialization(bytes_on_wire: int, link_bit_s: int | Fraction) -> Fraction:
    """Seconds to put the supplied bytes on the link."""
    return count(bytes_on_wire) * 8 / positive(link_bit_s)


def frame_delay(frames: int | Fraction, fps: int | Fraction) -> Fraction:
    """Seconds for exactly this many frames at the specified rational rate."""
    return nonnegative(frames) / positive(fps)


class TimingBasis(StrEnum):
    RATED = "rated"
    ESTIMATED = "estimated"
    MEASURED = "measured"


@dataclass(frozen=True)
class LatencyStage:
    label: str
    seconds: Fraction | None
    basis: TimingBasis
    provenance: str

    def __post_init__(self) -> None:
        if not self.label.strip() or not self.provenance.strip() or type(self.basis) is not TimingBasis:
            raise ValueError("latency_stage_provenance_required")
        if self.seconds is not None:
            nonnegative(self.seconds)
        elif self.basis is TimingBasis.MEASURED:
            raise ValueError("measurement_value_required")


@dataclass(frozen=True)
class LatencyBudget:
    stages: tuple[LatencyStage, ...]
    rated_subtotal_ms: Fraction
    estimated_subtotal_ms: Fraction
    measured_subtotal_ms: Fraction
    total_ms: Fraction | None
    margin_ms: Fraction | None
    interpretation: str
    assumptions: tuple[str, ...] = (
        "Sequential, non-overlapping stages measured or rated for the same path and traffic condition.",
        "Queueing, jitter, buffering and scanout need separate stages if applicable.",
        "A sum of stage measurements is not an end-to-end observation.",
    )


def latency_budget(stages: tuple[LatencyStage, ...], limit_ms: int | Fraction) -> LatencyBudget:
    limit = positive(limit_ms)
    if not stages or len({stage.label for stage in stages}) != len(stages):
        raise ValueError("unique_latency_stages_required")
    totals = {basis: Fraction(0) for basis in TimingBasis}
    for stage in stages:
        if stage.seconds is not None:
            totals[stage.basis] += nonnegative(stage.seconds) * 1000
    complete = all(stage.seconds is not None for stage in stages)
    total = sum(totals.values(), Fraction(0)) if complete else None
    if not complete:
        label = "incomplete"
    elif all(stage.basis is TimingBasis.MEASURED for stage in stages):
        label = "sum_of_measured_stages"
    else:
        label = "planning_estimate"
    return LatencyBudget(stages, totals[TimingBasis.RATED], totals[TimingBasis.ESTIMATED], totals[TimingBasis.MEASURED],
                         total, limit - total if total is not None else None, label)


@dataclass(frozen=True)
class BandwidthBudget:
    flow_wire_bit_s: tuple[Fraction, ...]
    background_wire_bit_s: Fraction | None
    capacity_wire_bit_s: Fraction
    target_fraction: Fraction
    projected_wire_bit_s: Fraction | None
    remaining_to_target_bit_s: Fraction | None
    assumptions: tuple[str, ...] = (
        "Rates use decimal bits per second and refer to one shared bottleneck and direction.",
        "Inputs are wire rates for that link, including the overhead counted at that link.",
        "Steady-state arithmetic does not establish queuing, jitter, multicast replication or clock quality.",
    )


def bandwidth_budget(
    rates: tuple[int | Fraction, ...], capacity: int | Fraction, target: Fraction, background: int | Fraction | None,
) -> BandwidthBudget:
    known = tuple(nonnegative(rate) for rate in rates)
    limit = positive(capacity)
    if not 0 < positive(target) <= 1:
        raise ValueError("utilization_target_out_of_range")
    competing = None if background is None else nonnegative(background)
    total = None if competing is None else sum(known, competing)
    return BandwidthBudget(known, competing, limit, target, total, None if total is None else limit * target - total)
