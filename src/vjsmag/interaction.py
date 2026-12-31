"""Typed declarations for an offline, synthetic audiovisual interaction loop."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import isfinite
import re

from .lineage import RevisionKey, text
from .signal_budget import positive
from .signal_types import Protocol

MAX_RUN_US = 120_000_000


def timestamp(value: int) -> None:
    if type(value) is not int or not 0 <= value <= MAX_RUN_US:
        raise ValueError("bounded_monotonic_microseconds_required")


def scalar(value: float) -> None:
    if type(value) not in (int, float) or not -1e9 <= value <= 1e9 or not isfinite(value):
        raise ValueError("bounded_finite_scalar_required")


def normalized(value: float) -> None:
    scalar(value)
    if not 0 <= value <= 1:
        raise ValueError("unit_interval_required")


def size(value: int, maximum: int) -> None:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError("bounded_positive_integer_required")


def label(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value) is None:
        raise ValueError("synthetic_channel_label_required")


class Modality(StrEnum):
    ENVIRONMENT = "environment"
    DEPTH_CAMERA = "depth_camera"
    LIDAR = "lidar"
    MOTION_TRACKING = "motion_tracking"
    OPTICAL_FLOW = "optical_flow"
    INFRARED = "infrared"
    CAPACITIVE = "capacitive"
    CONTROLLER = "controller"


class Feature(StrEnum):
    TEMPERATURE = "temperature"
    ILLUMINANCE = "illuminance"
    RANGE = "zone_range"
    MOTION = "zone_motion_speed"
    FLOW = "zone_flow_magnitude"
    INFRARED_LEVEL = "infrared_level"
    CONTACT = "contact_strength"
    CONTROL = "control_value"


class Unit(StrEnum):
    CELSIUS = "degC"
    LUX = "lx"
    METRE = "m"
    METRE_PER_SECOND = "m/s"
    PIXEL_PER_SECOND = "px/s"
    NORMALIZED = "normalized"


_UNITS = {
    Feature.TEMPERATURE: Unit.CELSIUS, Feature.ILLUMINANCE: Unit.LUX, Feature.RANGE: Unit.METRE,
    Feature.MOTION: Unit.METRE_PER_SECOND, Feature.FLOW: Unit.PIXEL_PER_SECOND,
    Feature.INFRARED_LEVEL: Unit.NORMALIZED, Feature.CONTACT: Unit.NORMALIZED, Feature.CONTROL: Unit.NORMALIZED,
}
_FEATURES = {
    Modality.ENVIRONMENT: (Feature.TEMPERATURE, Feature.ILLUMINANCE),
    Modality.DEPTH_CAMERA: (Feature.RANGE,), Modality.LIDAR: (Feature.RANGE,),
    Modality.MOTION_TRACKING: (Feature.MOTION,), Modality.OPTICAL_FLOW: (Feature.FLOW,),
    Modality.INFRARED: (Feature.INFRARED_LEVEL, Feature.RANGE),
    Modality.CAPACITIVE: (Feature.CONTACT,), Modality.CONTROLLER: (Feature.CONTROL,),
}


@dataclass(frozen=True)
class Microcontroller:
    board: str
    hardware_revision: str
    firmware_revision: str
    sample_clock: str

    def __post_init__(self) -> None:
        for value in (self.board, self.hardware_revision, self.firmware_revision, self.sample_clock):
            text(value, limit=128)


@dataclass(frozen=True)
class SerialFormat:
    board: Microcontroller
    baud: int
    data_bits: int
    parity: str
    stop_bits: int
    message_revision: str

    def __post_init__(self) -> None:
        size(self.baud, 10_000_000)
        if (type(self.data_bits) is not int or self.data_bits not in (7, 8)
                or self.parity not in ("none", "even", "odd")
                or type(self.stop_bits) is not int or self.stop_bits not in (1, 2)):
            raise ValueError("invalid_serial_format")
        text(self.message_revision, limit=128)


@dataclass(frozen=True)
class MidiControl:
    channel: int
    control_change: int

    def __post_init__(self) -> None:
        size(self.channel, 16)
        if type(self.control_change) is not int or not 0 <= self.control_change <= 127:
            raise ValueError("invalid_midi_cc")


@dataclass(frozen=True)
class OscControl:
    address: str

    def __post_init__(self) -> None:
        text(self.address, limit=128)
        if not re.fullmatch(r"(?:/[a-z][a-z0-9_-]*)+", self.address):
            raise ValueError("literal_osc_address_required")


@dataclass(frozen=True)
class InputLink:
    route: SerialFormat | MidiControl | OscControl | None = None

    def __post_init__(self) -> None:
        if self.route is not None and type(self.route) not in (SerialFormat, MidiControl, OscControl):
            raise ValueError("unsupported_synthetic_interface")

    @property
    def protocol(self) -> Protocol | None:
        if isinstance(self.route, MidiControl):
            return Protocol.MIDI
        if isinstance(self.route, OscControl):
            return Protocol.OSC
        return None


@dataclass(frozen=True)
class Calibration:
    device_revision: RevisionKey
    revision: RevisionKey
    reference: str
    raw_min: float
    raw_max: float
    output_min: float
    output_max: float
    uncertainty: float
    unit: Unit

    def __post_init__(self) -> None:
        if type(self.device_revision) is not RevisionKey or type(self.revision) is not RevisionKey or type(self.unit) is not Unit:
            raise ValueError("revision_and_calibration_unit_required")
        text(self.reference, limit=256)
        for value in (self.raw_min, self.raw_max, self.output_min, self.output_max, self.uncertainty):
            scalar(value)
        if self.raw_min >= self.raw_max or self.output_min >= self.output_max or self.uncertainty < 0:
            raise ValueError("invalid_calibration_range_or_uncertainty")

    def convert(self, raw: float) -> float | None:
        if not self.raw_min <= raw <= self.raw_max:
            return None
        fraction = (raw - self.raw_min) / (self.raw_max - self.raw_min)
        return self.output_min + fraction * (self.output_max - self.output_min)


@dataclass(frozen=True)
class Cadence:
    """An expected periodic sample rate. None declares a sparse event stream."""

    nominal_hz: Fraction | None

    def __post_init__(self) -> None:
        if self.nominal_hz is not None:
            rate = positive(self.nominal_hz)
            if rate > 1000:
                raise ValueError("nominal_sample_rate_out_of_range")
            object.__setattr__(self, "nominal_hz", rate)


@dataclass(frozen=True)
class Filter:
    median_window: int = 1
    alpha: float = 1.
    deadband: float = 0.
    minimum_confidence: float = .5
    reacquire_samples: int = 1
    freshness_us: int = 100_000
    processing_us: int = 0

    def __post_init__(self) -> None:
        if type(self.median_window) is not int or self.median_window not in (1, 3, 5, 7, 9):
            raise ValueError("bounded_odd_median_window_required")
        normalized(self.alpha)
        normalized(self.minimum_confidence)
        scalar(self.deadband)
        if self.alpha == 0 or self.deadband < 0:
            raise ValueError("invalid_smoothing_or_deadband")
        size(self.reacquire_samples, 16)
        size(self.freshness_us, MAX_RUN_US)
        timestamp(self.processing_us)


@dataclass(frozen=True)
class Sensor:
    id: str
    revision: RevisionKey
    modality: Modality
    feature: Feature
    cadence: Cadence
    calibration: Calibration
    filter: Filter
    link: InputLink = InputLink()
    environmental_opt_in: bool = False
    expected_noise_sigma: float | None = None

    def __post_init__(self) -> None:
        label(self.id)
        if type(self.revision) is not RevisionKey or type(self.modality) is not Modality or type(self.feature) is not Feature:
            raise ValueError("invalid_sensor_modality_or_revision")
        if self.feature not in _FEATURES[self.modality] or self.calibration.unit is not _UNITS[self.feature]:
            raise ValueError("sensor_feature_or_calibration_unit_mismatch")
        if self.revision != self.calibration.device_revision:
            raise ValueError("calibration_revision_mismatch")
        if isinstance(self.link.route, (MidiControl, OscControl)) and self.modality is not Modality.CONTROLLER:
            raise ValueError("control_interface_requires_controller_feature")
        if self.calibration.output_min < 0 and self.feature is not Feature.TEMPERATURE:
            raise ValueError("feature_requires_nonnegative_calibrated_range")
        if self.calibration.unit is Unit.NORMALIZED and self.calibration.output_max > 1:
            raise ValueError("feature_requires_normalized_calibrated_range")
        if type(self.environmental_opt_in) is not bool:
            raise ValueError("invalid_environmental_opt_in")
        if self.expected_noise_sigma is not None:
            scalar(self.expected_noise_sigma)
            if self.expected_noise_sigma < 0:
                raise ValueError("nonnegative_sensor_noise_required")

    @property
    def requires_opt_in(self) -> bool:
        return self.modality is not Modality.ENVIRONMENT or self.environmental_opt_in


class Curve(StrEnum):
    LINEAR = "linear"
    INVERTED = "inverted"
    SMOOTHSTEP = "smoothstep"


class Mix(StrEnum):
    PRIORITY = "priority"
    MEAN = "mean"
    FALLBACK_ON_CONFLICT = "fallback_on_conflict"


class ParameterDomain(StrEnum):
    VISUAL = "visual"
    SOUND = "sound"


@dataclass(frozen=True)
class Parameter:
    id: str
    fallback: float
    mix: Mix
    conflict_tolerance: float
    artistic_intent: str
    domain: ParameterDomain = ParameterDomain.VISUAL

    def __post_init__(self) -> None:
        label(self.id)
        normalized(self.fallback)
        normalized(self.conflict_tolerance)
        text(self.artistic_intent, limit=512)
        if type(self.mix) is not Mix or type(self.domain) is not ParameterDomain:
            raise ValueError("explicit_interaction_mix_and_domain_required")


@dataclass(frozen=True)
class Mapping:
    sensor: str
    parameter: str
    unit: Unit
    input_min: float
    input_max: float
    output_min: float
    output_max: float
    curve: Curve
    priority: int

    def __post_init__(self) -> None:
        for name in (self.sensor, self.parameter):
            label(name)
        for value in (self.input_min, self.input_max):
            scalar(value)
        for value in (self.output_min, self.output_max):
            normalized(value)
        size(self.priority, 1000)
        if (self.input_min >= self.input_max or self.output_min > self.output_max
                or type(self.curve) is not Curve or type(self.unit) is not Unit):
            raise ValueError("invalid_interaction_mapping")

    def map(self, value: float) -> float:
        scaled = min(1., max(0., (value - self.input_min) / (self.input_max - self.input_min)))
        if self.curve is Curve.INVERTED:
            scaled = 1. - scaled
        elif self.curve is Curve.SMOOTHSTEP:
            scaled = scaled * scaled * (3 - 2 * scaled)
        return self.output_min + scaled * (self.output_max - self.output_min)


@dataclass(frozen=True)
class Render:
    rate_hz: Fraction
    presentation_delay_us: int
    response_target_us: int

    def __post_init__(self) -> None:
        rate = positive(self.rate_hz)
        if not 1 <= rate <= 240:
            raise ValueError("bounded_render_cadence_required")
        object.__setattr__(self, "rate_hz", rate)
        timestamp(self.presentation_delay_us)
        size(self.response_target_us, MAX_RUN_US)


@dataclass(frozen=True)
class Design:
    purpose: str
    participant_invitation: str
    nonparticipation_option: str
    feedback_label: str

    def __post_init__(self) -> None:
        label(self.purpose)
        for value in (self.participant_invitation, self.nonparticipation_option, self.feedback_label):
            text(value, limit=512)


@dataclass(frozen=True)
class Pipeline:
    sensors: tuple[Sensor, ...]
    parameters: tuple[Parameter, ...]
    mappings: tuple[Mapping, ...]
    render: Render
    design: Design

    def __post_init__(self) -> None:
        if (type(self.sensors) is not tuple or type(self.parameters) is not tuple or type(self.mappings) is not tuple
                or not 1 <= len(self.sensors) <= 32 or not 1 <= len(self.parameters) <= 32 or len(self.mappings) > 128):
            raise ValueError("invalid_pipeline_inventory")
        sensors = {item.id: item for item in self.sensors}
        parameters = {item.id for item in self.parameters}
        pairs = {(item.sensor, item.parameter) for item in self.mappings}
        if len(sensors) != len(self.sensors) or len(parameters) != len(self.parameters) or len(pairs) != len(self.mappings):
            raise ValueError("duplicate_sensor_parameter_or_mapping")
        for item in self.mappings:
            sensor = sensors.get(item.sensor)
            if (sensor is None or item.parameter not in parameters or sensor.calibration.unit is not item.unit
                    or not sensor.calibration.output_min <= item.input_min < item.input_max <= sensor.calibration.output_max):
                raise ValueError("mapping_requires_compatible_calibrated_source")
