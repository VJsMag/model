"""Deterministic in-memory replay of synthetic interactions. No I/O adapters."""

from bisect import bisect_right
from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from math import ceil
from statistics import median

from .interaction import (
    MAX_RUN_US, Mapping, Mix, Parameter, ParameterDomain, Pipeline, Sensor, Unit, label, normalized, scalar, size, timestamp,
)
from .lineage import RevisionKey


@dataclass(frozen=True)
class SyntheticSample:
    sensor: str
    revision: RevisionKey
    sequence: int
    capture_us: int
    arrival_us: int
    raw: float
    confidence: float

    def __post_init__(self) -> None:
        label(self.sensor)
        if type(self.revision) is not RevisionKey or type(self.sequence) is not int or not 0 <= self.sequence < 2**32:
            raise ValueError("invalid_synthetic_sample_revision_or_sequence")
        timestamp(self.capture_us)
        timestamp(self.arrival_us)
        if self.arrival_us < self.capture_us:
            raise ValueError("arrival_precedes_capture")
        scalar(self.raw)
        normalized(self.confidence)


@dataclass(frozen=True)
class DeviceEvent:
    sensor: str
    at_us: int
    present: bool

    def __post_init__(self) -> None:
        label(self.sensor)
        timestamp(self.at_us)
        if type(self.present) is not bool:
            raise ValueError("explicit_device_presence_required")


@dataclass(frozen=True)
class ConsentWindow:
    """Simulated operator opt-in, supplied separately from sample and device data."""

    sensor: str
    revision: RevisionKey
    purpose: str
    starts_us: int
    expires_us: int
    revoked_us: int | None = None

    def __post_init__(self) -> None:
        label(self.sensor)
        label(self.purpose)
        if type(self.revision) is not RevisionKey:
            raise ValueError("exact_opt_in_revision_required")
        timestamp(self.starts_us)
        timestamp(self.expires_us)
        if self.starts_us >= self.expires_us:
            raise ValueError("nonempty_opt_in_window_required")
        if self.revoked_us is not None:
            timestamp(self.revoked_us)
            if not self.starts_us <= self.revoked_us <= self.expires_us:
                raise ValueError("invalid_opt_in_revocation_time")

    @property
    def end_us(self) -> int:
        return self.expires_us if self.revoked_us is None else self.revoked_us


@dataclass(frozen=True)
class SyntheticTrace:
    duration_us: int
    initially_present: frozenset[str]
    samples: tuple[SyntheticSample, ...]
    device_events: tuple[DeviceEvent, ...] = ()
    dropped_frames: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        size(self.duration_us, MAX_RUN_US)
        if (type(self.samples) is not tuple or type(self.device_events) is not tuple
                or type(self.initially_present) is not frozenset or type(self.dropped_frames) is not frozenset
                or len(self.samples) > 16_384 or len(self.device_events) > 256 or len(self.dropped_frames) > 4096
                or len(self.initially_present) > 32):
            raise ValueError("synthetic_trace_limit")
        if (any(type(item) is not SyntheticSample or item.arrival_us >= self.duration_us for item in self.samples)
                or any(type(item) is not DeviceEvent or item.at_us >= self.duration_us for item in self.device_events)
                or any(type(frame) is not int or frame < 0 for frame in self.dropped_frames)):
            raise ValueError("invalid_synthetic_trace_event")
        events = {(item.sensor, item.at_us) for item in self.device_events}
        if len(events) != len(self.device_events):
            raise ValueError("ambiguous_device_events")
        for key in self.initially_present:
            label(key)
        packets: dict[tuple[str, RevisionKey, int, int], tuple[float, float]] = {}
        for sample in self.samples:
            packet = sample.sensor, sample.revision, sample.sequence, sample.capture_us
            payload = sample.raw, sample.confidence
            if packets.setdefault(packet, payload) != payload:
                raise ValueError("conflicting_synthetic_sample_payload")


class ChannelStatus(StrEnum):
    AVAILABLE = "available"
    MISSING_DEVICE = "missing_device"
    OPT_IN_REQUIRED = "opt_in_required"
    NO_SAMPLE = "no_sample"
    STALE = "stale"
    UNSTABLE = "unstable"
    REACQUIRING = "reacquiring"
    OUT_OF_CALIBRATION = "out_of_calibration_range"


@dataclass(frozen=True)
class _Intervals:
    starts: tuple[int, ...]
    ends: tuple[int, ...]

    @classmethod
    def build(cls, pairs: list[tuple[int, int]]) -> "_Intervals":
        return cls(tuple(a for a, _ in pairs), tuple(b for _, b in pairs))

    def covers(self, a: int, b: int | Fraction) -> int | None:
        idx = bisect_right(self.starts, a) - 1
        return idx if idx >= 0 and b < self.ends[idx] else None


@dataclass(frozen=True)
class _Access:
    presence: _Intervals
    permission: _Intervals | None

    def window(self, a: int, b: int | Fraction) -> tuple[ChannelStatus, tuple[int, int] | None]:
        device = self.presence.covers(a, b)
        if device is None:
            return ChannelStatus.MISSING_DEVICE, None
        consent = self.permission.covers(a, b) if self.permission is not None else -1
        if consent is None:
            return ChannelStatus.OPT_IN_REQUIRED, None
        return ChannelStatus.AVAILABLE, (device, consent)


def _presence(trace: SyntheticTrace, sensor: str) -> _Intervals:
    since = 0 if sensor in trace.initially_present else None
    periods = []
    for item in sorted((x for x in trace.device_events if x.sensor == sensor), key=lambda x: x.at_us):
        if item.present and since is None:
            since = item.at_us
        elif not item.present and since is not None:
            if since < item.at_us:
                periods.append((since, item.at_us))
            since = None
    if since is not None:
        periods.append((since, trace.duration_us))
    return _Intervals.build(periods)


def _consent(sensor: Sensor, purpose: str, consent: tuple[ConsentWindow, ...]) -> _Intervals | None:
    if not sensor.requires_opt_in:
        return None
    intervals = sorted((x.starts_us, x.end_us) for x in consent
                       if x.sensor == sensor.id and x.revision == sensor.revision and x.purpose == purpose
                       and x.starts_us < x.end_us)
    if any(finish > start for (_, finish), (start, _) in zip(intervals, intervals[1:])):
        raise ValueError("overlapping_exact_opt_in_windows")
    return _Intervals.build(intervals)


@dataclass
class _Channel:
    sensor: Sensor
    access: _Access
    history: deque[float] = field(init=False)
    epoch: tuple[int, int] | None = None
    last: SyntheticSample | None = None
    last_presented_sequence: int | None = None
    value: float | None = None
    stable_samples: int = 0
    status: ChannelStatus = ChannelStatus.NO_SAMPLE
    admitted: int = 0
    sequence_gaps: int = 0
    reordered: int = 0
    unstable: int = 0
    outside_calibration: int = 0
    late: int = 0
    wrong_revision: int = 0
    max_period_deviation_us: Fraction | None = None

    def __post_init__(self) -> None:
        self.history = deque(maxlen=self.sensor.filter.median_window)

    def _clear_signal(self) -> None:
        self.history.clear()
        self.value = None
        self.stable_samples = 0
        self.status = ChannelStatus.NO_SAMPLE

    def _set_epoch(self, epoch: tuple[int, int] | None) -> None:
        if epoch != self.epoch:
            self._clear_signal()
            self.last = None
            self.last_presented_sequence = None
            self.epoch = epoch

    def receive(self, ready_us: int, sample: SyntheticSample) -> None:
        status, epoch = self.access.window(sample.capture_us, ready_us)
        if status is not ChannelStatus.AVAILABLE:
            return
        if sample.revision != self.sensor.revision:
            self.wrong_revision += 1
            return
        self._set_epoch(epoch)
        config = self.sensor.filter
        if self.last is not None:
            if sample.sequence <= self.last.sequence or sample.capture_us <= self.last.capture_us:
                self.reordered += 1
                return
            missing = sample.sequence - self.last.sequence - 1
            self.sequence_gaps += missing
            interval = sample.capture_us - self.last.capture_us
            rate = self.sensor.cadence.nominal_hz
            if not missing and rate is not None:
                deviation = abs(interval - Fraction(1_000_000) / rate)
                self.max_period_deviation_us = max(self.max_period_deviation_us or Fraction(0), deviation)
            if missing or ready_us - self.last.capture_us >= config.freshness_us:
                self._clear_signal()
        self.last = sample
        self.admitted += 1
        if ready_us - sample.capture_us >= config.freshness_us:
            self.late += 1
            self._clear_signal()
            self.status = ChannelStatus.STALE
            return
        if sample.confidence < config.minimum_confidence:
            self.unstable += 1
            self._clear_signal()
            self.status = ChannelStatus.UNSTABLE
            return
        calibrated = self.sensor.calibration.convert(sample.raw)
        if calibrated is None:
            self.outside_calibration += 1
            self._clear_signal()
            self.status = ChannelStatus.OUT_OF_CALIBRATION
            return
        self.history.append(calibrated)
        typical = median(self.history)
        if self.value is None:
            self.value = typical
        elif abs(typical - self.value) > config.deadband:
            self.value += config.alpha * (typical - self.value)
        self.stable_samples += 1
        self.status = (ChannelStatus.AVAILABLE if self.stable_samples >= config.reacquire_samples
                       else ChannelStatus.REACQUIRING)

    def advance(self, latch_us: Fraction) -> None:
        _, epoch = self.access.window(int(latch_us), latch_us)
        self._set_epoch(epoch)

    def observe(self, latch_us: Fraction, present_us: Fraction) -> ChannelStatus:
        # Consent or connection can change after the frame latch. Pending future
        # input still belongs to the scheduler and will be validated independently.
        present_status, epoch = self.access.window(int(present_us), present_us)
        if present_status is not ChannelStatus.AVAILABLE:
            return present_status
        if self.last is None or self.epoch != epoch or self.last.capture_us > latch_us:
            return ChannelStatus.NO_SAMPLE
        if present_us - self.last.capture_us >= self.sensor.filter.freshness_us:
            return ChannelStatus.STALE
        return self.status


class Cue(StrEnum):
    INVITATION = "invitation"
    ACTIVE = "active"
    DEGRADED = "degraded"
    SHARED_CONTROL = "shared_control"


class Response(StrEnum):
    MAPPED_SAMPLE = "mapped_sample"
    FALLBACK = "fallback"
    CONFLICT_FALLBACK = "conflict_fallback"


@dataclass(frozen=True)
class ParameterValue:
    id: str
    domain: ParameterDomain
    value: float
    response: Response
    conflict: bool


@dataclass(frozen=True)
class Feedback:
    cue: Cue
    text: str
    alternative: str


@dataclass(frozen=True)
class Frame:
    number: int
    latch_us: Fraction
    presentation_us: Fraction
    parameters: tuple[ParameterValue, ...]
    channels: tuple[tuple[str, ChannelStatus], ...]
    feedback: Feedback


@dataclass(frozen=True)
class ChannelMetrics:
    sensor: str
    nominal_hz: Fraction | None
    device_revision: RevisionKey
    calibration: RevisionKey
    uncertainty: float
    expected_noise_sigma: float | None
    unit: Unit
    max_period_deviation_us: Fraction | None
    admitted_samples: int
    observed_sequence_gaps: int
    reordered_samples: int
    unstable_samples: int
    outside_calibration: int
    too_late_samples: int
    wrong_revision_samples: int


@dataclass(frozen=True)
class Latency:
    sensor: str
    acquisition_to_arrival_us: int
    filter_processing_us: int
    wait_for_render_us: Fraction
    presentation_delay_us: int

    @property
    def total_us(self) -> Fraction:
        return (self.acquisition_to_arrival_us + self.filter_processing_us
                + self.wait_for_render_us + self.presentation_delay_us)


@dataclass(frozen=True)
class LatencySummary:
    observations: int
    p50_us: Fraction | None
    p95_us: Fraction | None
    maximum_us: Fraction | None
    target_us: int
    over_target: int


@dataclass(frozen=True)
class Simulation:
    frames: tuple[Frame, ...]
    dropped_frames: tuple[int, ...]
    sensors: tuple[ChannelMetrics, ...]
    latency: LatencySummary
    contributions: tuple[Latency, ...]
    status: str = field(default="synthetic_model_only", init=False)


def _mix(parameter: Parameter, options: list[tuple[Mapping, float]]) -> tuple[ParameterValue, tuple[str, ...]]:
    if not options:
        return ParameterValue(parameter.id, parameter.domain, parameter.fallback, Response.FALLBACK, False), ()
    spread = max(value for _, value in options) - min(value for _, value in options)
    conflict = spread > parameter.conflict_tolerance
    if parameter.mix is Mix.PRIORITY:
        priority = min(item.priority for item, _ in options)
        options = [(item, value) for item, value in options if item.priority == priority]
        tied_conflict = max(v for _, v in options) - min(v for _, v in options) > parameter.conflict_tolerance
        if tied_conflict:
            return ParameterValue(parameter.id, parameter.domain, parameter.fallback, Response.CONFLICT_FALLBACK, True), ()
    elif parameter.mix is Mix.FALLBACK_ON_CONFLICT and conflict:
        return ParameterValue(parameter.id, parameter.domain, parameter.fallback, Response.CONFLICT_FALLBACK, True), ()
    result = sum(value for _, value in options) / len(options)
    return ParameterValue(parameter.id, parameter.domain, result, Response.MAPPED_SAMPLE, conflict), tuple(
        item.sensor for item, _ in options)


def _feedback(pipeline: Pipeline, parameters: tuple[ParameterValue, ...],
              states: tuple[tuple[str, ChannelStatus], ...]) -> Feedback:
    alternative = pipeline.design.nonparticipation_option
    if any(value.conflict for value in parameters):
        return Feedback(Cue.SHARED_CONTROL, "Several inputs are affecting the same part of the work.", alternative)
    if any(status in (ChannelStatus.MISSING_DEVICE, ChannelStatus.STALE, ChannelStatus.UNSTABLE, ChannelStatus.REACQUIRING,
                      ChannelStatus.OUT_OF_CALIBRATION) for _, status in states):
        return Feedback(Cue.DEGRADED, alternative, alternative)
    if any(value.response is Response.MAPPED_SAMPLE for value in parameters):
        return Feedback(Cue.ACTIVE, pipeline.design.feedback_label, alternative)
    return Feedback(Cue.INVITATION, pipeline.design.participant_invitation, alternative)


def _metrics(channel: _Channel) -> ChannelMetrics:
    calibration = channel.sensor.calibration
    return ChannelMetrics(channel.sensor.id, channel.sensor.cadence.nominal_hz, channel.sensor.revision, calibration.revision,
                          calibration.uncertainty, channel.sensor.expected_noise_sigma, calibration.unit,
                          channel.max_period_deviation_us, channel.admitted, channel.sequence_gaps,
                          channel.reordered, channel.unstable, channel.outside_calibration, channel.late,
                          channel.wrong_revision)


def _summarize(latency: list[Latency], target: int) -> LatencySummary:
    values = sorted(x.total_us for x in latency)
    size = len(values)
    return LatencySummary(size, values[ceil(Fraction(size, 2)) - 1] if values else None,
                          values[ceil(Fraction(95 * size, 100)) - 1] if values else None,
                          values[-1] if values else None, target, sum(item > target for item in values))


def simulate(pipeline: Pipeline, trace: SyntheticTrace, *,
             consent: tuple[ConsentWindow, ...] = ()) -> Simulation:
    """Replay a fixture in a shared monotonic clock. Omitted opt-in denies audience features."""
    if type(trace) is not SyntheticTrace or type(consent) is not tuple or len(consent) > 256:
        raise ValueError("bounded_synthetic_replay_required")
    if any(type(x) is not ConsentWindow for x in consent):
        raise ValueError("explicit_synthetic_opt_in_required")
    sensors = {sensor.id: sensor for sensor in pipeline.sensors}
    referenced = {event.sensor for group in (trace.samples, trace.device_events, consent) for event in group}
    if (referenced | trace.initially_present) - sensors.keys():
        raise ValueError("unknown_sensor_channel")
    render = pipeline.render
    period = Fraction(1_000_000) / render.rate_hz
    count = max(0, ceil((trace.duration_us - render.presentation_delay_us) / period))
    if count > 4096 or any(frame >= count for frame in trace.dropped_frames):
        raise ValueError("render_frame_limit_or_unknown_drop")

    channels = {
        key: _Channel(sensors[key], _Access(_presence(trace, key), _consent(sensors[key], pipeline.design.purpose, consent)))
        for key in sorted(sensors)
    }
    pending = sorted(((sample.arrival_us + sensors[sample.sensor].filter.processing_us, sample) for sample in trace.samples),
                     key=lambda x: (x[0], x[1].sensor, x[1].sequence, x[1].capture_us, x[1].raw, x[1].confidence))
    index = 0
    mappings: dict[str, list[Mapping]] = defaultdict(list)
    for mapping in sorted(pipeline.mappings, key=lambda x: (x.parameter, x.sensor)):
        mappings[mapping.parameter].append(mapping)
    parameters = sorted(pipeline.parameters, key=lambda x: x.id)
    frames = []
    latency = []
    for number in range(count):
        latch = number * period
        present = latch + render.presentation_delay_us
        while index < len(pending) and pending[index][0] <= latch:
            ready, item = pending[index]
            channels[item.sensor].receive(ready, item)
            index += 1
        for channel in channels.values():
            channel.advance(latch)
        if number in trace.dropped_frames:
            continue
        states = {key: channel.observe(latch, present) for key, channel in channels.items()}
        values = []
        contributed: set[str] = set()
        for parameter in parameters:
            choices = []
            for mapping in mappings[parameter.id]:
                channel = channels[mapping.sensor]
                if states[mapping.sensor] is ChannelStatus.AVAILABLE and channel.value is not None:
                    choices.append((mapping, mapping.map(channel.value)))
            result, sources = _mix(parameter, choices)
            values.append(result)
            contributed.update(sources)
        for key in sorted(contributed):
            channel = channels[key]
            latest = channel.last
            if latest is not None and latest.sequence != channel.last_presented_sequence:
                ready = latest.arrival_us + channel.sensor.filter.processing_us
                latency.append(Latency(key, latest.arrival_us - latest.capture_us,
                                       channel.sensor.filter.processing_us, latch - ready,
                                       render.presentation_delay_us))
                channel.last_presented_sequence = latest.sequence
        state_values = tuple(states.items())
        rendered = tuple(values)
        frames.append(Frame(number, latch, present, rendered, state_values, _feedback(pipeline, rendered, state_values)))
    return Simulation(tuple(frames), tuple(sorted(trace.dropped_frames)),
                      tuple(_metrics(channel) for channel in channels.values()),
                      _summarize(latency, render.response_target_us), tuple(latency))
