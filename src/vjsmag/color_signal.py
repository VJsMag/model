"""Explicit signal metadata, code ranges and non-constant-luminance matrices."""

from dataclasses import dataclass, fields
from enum import StrEnum
from fractions import Fraction
from math import floor

from .color_math import RGBEncoding, Referent, Scale, Space, Transfer, Triple, number, vector
from .signal_budget import Sampling


class DigitalRange(StrEnum):
    FULL = "full"
    LIMITED = "limited"


class Components(StrEnum):
    RGB = "rgb_identity"
    BT709 = "bt709_ycbcr"
    BT2020 = "bt2020_non_constant_luminance"


class Siting(StrEnum):
    CENTER = "center"
    LEFT = "left"
    TOP_LEFT = "top_left"


class SampleType(StrEnum):
    INTEGER = "integer"
    FLOAT = "float"


class Excursions(StrEnum):
    PRESERVE = "preserve_container_headroom"
    CLIP = "clip_to_nominal_range"
    REJECT = "reject_outside_nominal_range"


@dataclass(frozen=True)
class HDRMetadata:
    mastering_peak_cd_m2: float | None = None
    mastering_black_cd_m2: float | None = None
    max_cll_cd_m2: float | None = None
    max_fall_cd_m2: float | None = None

    def __post_init__(self) -> None:
        values = (self.mastering_peak_cd_m2, self.mastering_black_cd_m2, self.max_cll_cd_m2, self.max_fall_cd_m2)
        if all(value is None for value in values):
            raise ValueError("use_null_for_absent_hdr_metadata")
        for value in values:
            if value is not None:
                number(value)
                if value < 0:
                    raise ValueError("hdr_metadata_requires_nonnegative_luminance")
        if (self.mastering_peak_cd_m2 is not None and
                self.mastering_peak_cd_m2 <= (self.mastering_black_cd_m2 or 0)):
            raise ValueError("invalid_mastering_display_luminance_range")
        if (self.max_cll_cd_m2 is not None and self.max_fall_cd_m2 is not None
                and self.max_fall_cd_m2 > self.max_cll_cd_m2):
            raise ValueError("max_fall_exceeds_max_cll")


@dataclass(frozen=True)
class SignalEncoding:
    rgb: RGBEncoding
    matrix: Components
    sampling: Sampling
    bit_depth: int
    sample_type: SampleType
    digital_range: DigitalRange
    chroma_siting: Siting | None = None

    def __post_init__(self) -> None:
        if type(self.rgb) is not RGBEncoding:
            raise ValueError("explicit_rgb_encoding_required")
        for value, cls in ((self.matrix, Components), (self.sampling, Sampling), (self.sample_type, SampleType),
                           (self.digital_range, DigitalRange)):
            if type(value) is not cls:
                raise ValueError("explicit_signal_encoding_required")
        if (self.matrix is Components.RGB) != (self.sampling is Sampling.RGB):
            raise ValueError("component_matrix_and_sampling_disagree")
        if self.matrix is not Components.RGB and self.rgb.transfer is Transfer.LINEAR:
            raise ValueError("nonconstant_luminance_matrix_requires_nonlinear_rgb")
        if type(self.bit_depth) is not int:
            raise ValueError("invalid_signal_bit_depth")
        if self.sample_type is SampleType.FLOAT:
            if self.bit_depth not in (16, 32) or self.digital_range is not DigitalRange.FULL or self.matrix is not Components.RGB:
                raise ValueError("only_full_range_rgb_float_signals_supported")
        elif not 8 <= self.bit_depth <= 16:
            raise ValueError("integer_color_requires_8_to_16_bits")
        if self.sampling in (Sampling.YUV_422, Sampling.YUV_420):
            if type(self.chroma_siting) is not Siting:
                raise ValueError("subsampling_requires_chroma_siting")
        elif self.chroma_siting is not None:
            raise ValueError("chroma_siting_only_applies_to_subsampled_signals")


@dataclass(frozen=True)
class SignalTags:
    space: Space | None = None
    transfer: Transfer | None = None
    referent: Referent | None = None
    scale: Scale | None = None
    matrix: Components | None = None
    sampling: Sampling | None = None
    bit_depth: int | None = None
    sample_type: SampleType | None = None
    digital_range: DigitalRange | None = None
    chroma_siting: Siting | None = None
    hdr: HDRMetadata | None = None

    def __post_init__(self) -> None:
        for value, cls in ((self.space, Space), (self.transfer, Transfer), (self.referent, Referent), (self.scale, Scale),
                           (self.matrix, Components), (self.sampling, Sampling), (self.bit_depth, int),
                           (self.sample_type, SampleType), (self.digital_range, DigitalRange), (self.chroma_siting, Siting),
                           (self.hdr, HDRMetadata)):
            if value is not None and type(value) is not cls:
                raise ValueError("invalid_color_metadata_field")
        if self.bit_depth is not None and not 8 <= self.bit_depth <= 32:
            raise ValueError("invalid_signal_bit_depth")
        if self.hdr is not None and self.transfer not in (None, Transfer.PQ, Transfer.HLG_OETF):
            raise ValueError("hdr_metadata_conflicts_with_transfer")

    @classmethod
    def from_encoding(cls, value: SignalEncoding, hdr: HDRMetadata | None = None) -> "SignalTags":
        return cls(value.rgb.space, value.rgb.transfer, value.rgb.referent, value.rgb.scale, value.matrix, value.sampling,
                   value.bit_depth, value.sample_type, value.digital_range, value.chroma_siting, hdr)

    def missing(self) -> tuple[str, ...]:
        required: tuple[str, ...] = ("space", "transfer", "referent", "scale", "matrix", "sampling", "bit_depth",
                                     "sample_type", "digital_range")
        if self.sampling in (Sampling.YUV_422, Sampling.YUV_420):
            required += ("chroma_siting",)
        return tuple(key for key in required if getattr(self, key) is None)

    def resolve(self) -> SignalEncoding:
        if (self.space is None or self.transfer is None or self.referent is None or self.scale is None
                or self.matrix is None or self.sampling is None or self.bit_depth is None or self.sample_type is None
                or self.digital_range is None):
            raise ValueError("incomplete_color_metadata")
        return SignalEncoding(RGBEncoding(self.space, self.transfer, self.referent, self.scale), self.matrix, self.sampling,
                              self.bit_depth, self.sample_type, self.digital_range, self.chroma_siting)


@dataclass(frozen=True)
class MetadataAudit:
    source_missing: tuple[str, ...]
    destination_missing: tuple[str, ...]
    lost: tuple[str, ...]
    changed: tuple[str, ...]
    introduced: tuple[str, ...]


def audit_metadata(source: SignalTags, destination: SignalTags) -> MetadataAudit:
    """Compare untransformed tags. Metadata introduction never supplies source authority."""
    def changes(before: object, after: object) -> tuple[bool, bool, bool]:
        return before is not None and after is None, before is not None and after is not None and before != after, (
            before is None and after is not None)

    lost: list[str] = []
    changed: list[str] = []
    introduced: list[str] = []
    for field in fields(SignalTags):
        before, after = getattr(source, field.name), getattr(destination, field.name)
        if isinstance(before, HDRMetadata) and isinstance(after, HDRMetadata):
            for member in fields(HDRMetadata):
                member_name = f"hdr.{member.name}"
                for result, flag in zip((lost, changed, introduced),
                                        changes(getattr(before, member.name), getattr(after, member.name)), strict=True):
                    if flag:
                        result.append(member_name)
        else:
            for result, flag in zip((lost, changed, introduced), changes(before, after), strict=True):
                if flag:
                    result.append(field.name)
    return MetadataAudit(source.missing(), destination.missing(), tuple(lost), tuple(changed), tuple(introduced))


type Codes = tuple[int, int, int]
type Normalized = tuple[Fraction, Fraction, Fraction]


def _levels(encoding: SignalEncoding, index: int) -> tuple[int, int, int, int]:
    if encoding.sample_type is not SampleType.INTEGER:
        raise ValueError("code_value_conversion_requires_integer_signal")
    chroma = encoding.matrix is not Components.RGB and index > 0
    if encoding.digital_range is DigitalRange.FULL:
        top = (1 << encoding.bit_depth) - 1
        return 0, top, (1 << (encoding.bit_depth - 1)) if chroma else 0, top
    scale = 1 << (encoding.bit_depth - 8)
    return (16 * scale, 240 * scale, 128 * scale, 224 * scale) if chroma else (16 * scale, 235 * scale, 16 * scale, 219 * scale)


def _bounded(code: Fraction, low: int, high: int, maximum: int, policy: Excursions) -> tuple[Fraction, bool]:
    if type(policy) is not Excursions:
        raise ValueError("explicit_range_excursion_policy_required")
    if policy is Excursions.PRESERVE:
        if not 0 <= code <= maximum:
            raise ValueError("outside_physical_integer_codes")
        return code, False
    if low <= code <= high:
        return code, False
    if policy is Excursions.REJECT:
        raise ValueError("outside_nominal_code_range")
    return min(Fraction(high), max(Fraction(low), code)), True


@dataclass(frozen=True)
class Unpacked:
    values: Normalized
    nominal_excursions: tuple[int, ...]
    clipped: tuple[int, ...]


def unpack_codes(codes: Codes, encoding: SignalEncoding, *, policy: Excursions) -> Unpacked:
    if type(codes) is not tuple or len(codes) != 3 or any(type(value) is not int for value in codes):
        raise ValueError("integer_color_triplet_required")
    maximum = (1 << encoding.bit_depth) - 1
    if any(not 0 <= value <= maximum for value in codes):
        raise ValueError("outside_physical_integer_codes")
    normalized, outside, clipped = [], [], []
    for idx, code in enumerate(codes):
        low, high, origin, span = _levels(encoding, idx)
        value, changed = _bounded(Fraction(code), low, high, maximum, policy)
        normalized.append((value - origin) / span)
        if not low <= code <= high:
            outside.append(idx)
        if changed:
            clipped.append(idx)
    return Unpacked((normalized[0], normalized[1], normalized[2]), tuple(outside), tuple(clipped))


@dataclass(frozen=True)
class Packed:
    codes: Codes
    nominal_excursions: tuple[int, ...]
    clipped: tuple[int, ...]
    quantization_error: Normalized


def pack_codes(values: tuple[Fraction | float, Fraction | float, Fraction | float], encoding: SignalEncoding,
               *, policy: Excursions) -> Packed:
    if type(values) is not tuple or len(values) != 3:
        raise ValueError("three_normalized_components_required")
    maximum = (1 << encoding.bit_depth) - 1
    codes, outside, clipped, errors = [], [], [], []
    for idx, raw in enumerate(values):
        if not isinstance(raw, Fraction):
            number(raw)
        elif not -1e9 <= raw <= 1e9:
            raise ValueError("finite_bounded_color_value_required")
        low, high, origin, span = _levels(encoding, idx)
        unrounded = Fraction(str(raw)) * span + origin
        bounded, changed = _bounded(unrounded, low, high, maximum, policy)
        code = floor(bounded + Fraction(1, 2))
        codes.append(code)
        errors.append((code - bounded) / span)
        if not low <= unrounded <= high:
            outside.append(idx)
        if changed:
            clipped.append(idx)
    return Packed((codes[0], codes[1], codes[2]), tuple(outside), tuple(clipped), (errors[0], errors[1], errors[2]))


def _weights(matrix: Components) -> tuple[float, float, float]:
    if matrix is Components.BT709:
        red, blue = .2126, .0722
    elif matrix is Components.BT2020:
        red, blue = .2627, .0593
    else:
        raise ValueError("known_nonlinear_ycbcr_matrix_required")
    return red, 1 - red - blue, blue


def rgb_to_ycbcr(rgb_prime: Triple, matrix: Components) -> Triple:
    vector(rgb_prime)
    red, green, blue = rgb_prime
    kr, kg, kb = _weights(matrix)
    luma = kr * red + kg * green + kb * blue
    return luma, (blue - luma) / (2 * (1 - kb)), (red - luma) / (2 * (1 - kr))


def ycbcr_to_rgb(ycbcr: Triple, matrix: Components) -> Triple:
    vector(ycbcr)
    luma, cb, cr = ycbcr
    kr, kg, kb = _weights(matrix)
    red, blue = luma + 2 * (1 - kr) * cr, luma + 2 * (1 - kb) * cb
    return red, (luma - kr * red - kb * blue) / kg, blue
