"""Storage, active payload and playback checks on declared or synthetic measurements."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import ceil

from .film_formats import Alpha, AudioFormat, Cadence, VideoFormat
from .film_timing import frame_index, frame_rate
from .lineage import text
from .signal_budget import Calculation, count, nonnegative, pcm_payload, positive, video_payload


class RateBasis(StrEnum):
    ASSUMED = "assumed_for_planning"
    DECLARED = "declared_by_caller"
    MEASURED = "measurement_supplied_by_caller"


class RateScope(StrEnum):
    VIDEO = "video_payload"
    AUDIO = "audio_payload"
    WHOLE_FILE = "muxed_file"
    PLAYBACK_LOAD = "aggregate_playback_payload"


@dataclass(frozen=True)
class Bitrate:
    average_bit_s: Fraction | None
    peak_bit_s: Fraction | None
    basis: RateBasis
    scope: RateScope
    reference: str
    peak_window_s: Fraction | None = None

    def __post_init__(self) -> None:
        text(self.reference, limit=256)
        if type(self.basis) is not RateBasis or type(self.scope) is not RateScope:
            raise ValueError("explicit_bitrate_scope_and_basis_required")
        for field in ("average_bit_s", "peak_bit_s", "peak_window_s"):
            value = getattr(self, field)
            if value is not None:
                object.__setattr__(self, field, positive(value))
        if self.peak_bit_s is not None and self.average_bit_s is not None and self.peak_bit_s < self.average_bit_s:
            raise ValueError("peak_bitrate_below_average")
        if self.peak_window_s is not None and self.peak_bit_s is None:
            raise ValueError("peak_window_requires_peak_bitrate")


def active_picture_rate(video: VideoFormat) -> Calculation:
    if (video.cadence is not Cadence.CONSTANT or video.fps is None or video.raster is None
            or video.sampling is None or video.bits_per_component is None):
        raise ValueError("active_picture_rate_requires_known_constant_video")
    if video.alpha is None:
        raise ValueError("active_picture_rate_requires_known_alpha")
    picture = video_payload(video.raster.width_px, video.raster.height_px, video.fps, video.bits_per_component, video.sampling)
    if video.alpha is Alpha.NONE:
        return picture
    alpha = video.raster.width_px * video.raster.height_px * video.fps * video.bits_per_component
    return Calculation(picture.value + alpha, picture.unit,
                       (*picture.assumptions, "Includes a full-resolution alpha channel of the same component depth."))


def packed_pcm_rate(audio: AudioFormat) -> Calculation:
    if (audio.codec is None or audio.codec.codec != "pcm" or audio.sample_rate_hz is None
            or audio.bits_per_sample is None or audio.layout is None):
        raise ValueError("packed_pcm_rate_requires_known_pcm_format")
    return pcm_payload(audio.sample_rate_hz, len(audio.layout), audio.bits_per_sample)


def average_file_rate(size_bytes: int, duration_s: int | Fraction, *, basis: RateBasis, reference: str) -> Bitrate:
    """Derive muxed average bit/s from an externally supplied byte size and elapsed duration."""
    average = 8 * count(size_bytes) / positive(duration_s)
    return Bitrate(average, None, basis, RateScope.WHOLE_FILE, reference)


@dataclass(frozen=True)
class TimedStream:
    id: str
    bitrate: Bitrate
    duration_s: Fraction

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        object.__setattr__(self, "duration_s", nonnegative(self.duration_s))


@dataclass(frozen=True)
class Storage:
    bytes_per_copy: int | None
    bytes_total: int | None
    known_subtotal_bytes_per_copy: int
    copies: int
    missing_average: tuple[str, ...]
    sources: tuple[tuple[str, Bitrate], ...]
    assumptions: tuple[str, ...]

    @property
    def total_gb(self) -> Fraction | None:
        return None if self.bytes_total is None else Fraction(self.bytes_total, 10**9)

    @property
    def total_gib(self) -> Fraction | None:
        return None if self.bytes_total is None else Fraction(self.bytes_total, 2**30)


def _storage(known_bytes: Fraction, *, copies: int, missing: tuple[str, ...], sources: tuple[tuple[str, Bitrate], ...],
             assumptions: tuple[str, ...]) -> Storage:
    amount = ceil(known_bytes)
    return Storage(None if missing else amount, None if missing else amount * copies,
                   amount, copies, missing, sources, assumptions)


def storage_plan(streams: tuple[TimedStream, ...], *, mux_overhead_fraction: Fraction, fixed_bytes_per_copy: int,
                 copies: int) -> Storage:
    """Budget one file containing packed streams, or one already muxed average, then copy it."""
    if not 1 <= len(streams) <= 64 or len({item.id for item in streams}) != len(streams):
        raise ValueError("unique_timed_storage_streams_required")
    count(copies)
    overhead = nonnegative(mux_overhead_fraction)
    if type(fixed_bytes_per_copy) is not int or fixed_bytes_per_copy < 0:
        raise ValueError("nonnegative_fixed_bytes_required")
    scopes = {item.bitrate.scope for item in streams}
    if RateScope.PLAYBACK_LOAD in scopes:
        raise ValueError("playback_load_is_not_file_storage_rate")
    if RateScope.WHOLE_FILE in scopes and (len(streams) != 1 or overhead or fixed_bytes_per_copy):
        raise ValueError("whole_file_rate_already_includes_muxed_overhead")
    known_bits = Fraction(0)
    missing = []
    for item in sorted(streams, key=lambda x: x.id):
        if item.duration_s:
            average = item.bitrate.average_bit_s
            if average is None:
                missing.append(item.id)
            else:
                known_bits += average * item.duration_s
    return _storage(
        known_bits / 8 * (1 + overhead) + fixed_bytes_per_copy,
        copies=copies, missing=tuple(missing), sources=tuple(sorted((item.id, item.bitrate) for item in streams)),
        assumptions=(
            "Bitrates are decimal bits/s. Stream durations are in seconds. Peak rates are excluded.",
            "Apply declared fractional overhead to known payload bytes and add fixed bytes.",
            "Round up bytes for one file before multiplying by full-copy count.",
        ),
    )


def image_storage(frames: int, average_bytes_per_image: int | Fraction | None, *, copies: int,
                  average_reference: str) -> Storage:
    count(copies)
    frame_index(frames)
    text(average_reference, limit=256)
    known = 0 if average_bytes_per_image is None else positive(average_bytes_per_image) * frames
    # Images are separately encoded files. The supplied average describes the sequence, including file overhead.
    return _storage(Fraction(known), copies=copies, missing=("average_bytes_per_image",) if frames and known == 0 else (),
                    sources=(), assumptions=("Sequence size is estimated from the supplied whole-image byte average.",
                                              "For exact storage, sum individual file sizes in a complete inventory.",
                                              average_reference))


@dataclass(frozen=True)
class PlaybackObservation:
    requested_frames: int
    dropped_frames: int
    sustained_read_bit_s: Fraction | None
    burst_read_bit_s: Fraction | None
    read_burst_window_s: Fraction | None
    decode_p95_s: Fraction | None
    reference: str

    def __post_init__(self) -> None:
        count(frame_index(self.requested_frames))
        if frame_index(self.dropped_frames) > self.requested_frames:
            raise ValueError("dropped_frames_exceed_requested_frames")
        text(self.reference, limit=256)
        for field in ("sustained_read_bit_s", "burst_read_bit_s", "read_burst_window_s", "decode_p95_s"):
            value = getattr(self, field)
            if value is not None:
                object.__setattr__(self, field, nonnegative(value))
        if self.read_burst_window_s is not None and (not self.read_burst_window_s or self.burst_read_bit_s is None):
            raise ValueError("read_burst_window_requires_rate")


@dataclass(frozen=True)
class Playback:
    status: str
    dropped_fraction: Fraction
    frame_budget_s: Fraction
    read_margin_bit_s: Fraction | None
    burst_margin_bit_s: Fraction | None
    decode_margin_s: Fraction | None
    findings: tuple[str, ...]
    observation: str
    assumptions: tuple[str, ...] = (
        "Compare aggregate playback file demand and read observations on the same path.",
        "Compare peaks only when their sampling windows match.",
        "Decode p95 is one stage of the frame interval. Read or decode overages are investigation leads.",
    )


def playback_estimate(observation: PlaybackObservation, demand: Bitrate, rate: int | Fraction) -> Playback:
    if demand.scope not in (RateScope.WHOLE_FILE, RateScope.PLAYBACK_LOAD):
        raise ValueError("playback_requires_whole_file_or_aggregate_demand")
    budget = 1 / frame_rate(rate)
    read = (None if observation.sustained_read_bit_s is None or demand.average_bit_s is None
            else observation.sustained_read_bit_s - demand.average_bit_s)
    peak = None
    if (observation.burst_read_bit_s is not None and demand.peak_bit_s is not None
            and observation.read_burst_window_s is not None and observation.read_burst_window_s == demand.peak_window_s):
        peak = observation.burst_read_bit_s - demand.peak_bit_s
    decode = None if observation.decode_p95_s is None else budget - observation.decode_p95_s
    findings = []
    if observation.dropped_frames:
        findings.append("dropped_frames_observed")
    for value, label in ((read, "sustained_read"), (peak, "peak_read"), (decode, "decode_frame_budget")):
        if value is None:
            findings.append(label + "_unverified")
        elif value < 0:
            findings.append(label + "_shortfall")
    if observation.dropped_frames:
        status = "degraded_observation"
    elif any(value is not None and value < 0 for value in (read, peak, decode)):
        status = "budget_shortfall"
    elif read is None or decode is None or demand.peak_bit_s is not None and peak is None:
        status = "insufficient_playback_measurements"
    else:
        status = "within_declared_budget"
    return Playback(status, Fraction(observation.dropped_frames, observation.requested_frames), budget,
                    read, peak, decode, tuple(findings), observation.reference)
