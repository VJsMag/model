"""Small deterministic RGB, transfer and gamut references with explicit domains."""

from dataclasses import dataclass
from enum import StrEnum
from math import exp, isfinite, log, sqrt

type Triple = tuple[float, float, float]
type XY = tuple[float, float]
type Matrix = tuple[Triple, Triple, Triple]


def number(value: float) -> None:
    if type(value) not in (int, float) or not -1e9 <= value <= 1e9 or not isfinite(value):
        raise ValueError("finite_bounded_color_value_required")


def vector(value: Triple) -> None:
    if type(value) is not tuple or len(value) != 3:
        raise ValueError("three_color_components_required")
    for item in value:
        number(item)


def dot(a: Triple, b: Triple) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def apply(matrix: Matrix, value: Triple) -> Triple:
    a, b, c = matrix
    return dot(a, value), dot(b, value), dot(c, value)


def _cross(a: Triple, b: Triple) -> Triple:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def _scale(value: Triple, scale: float) -> Triple:
    return value[0] * scale, value[1] * scale, value[2] * scale


def _transpose(matrix: Matrix) -> Matrix:
    a, b, c = matrix
    return (a[0], b[0], c[0]), (a[1], b[1], c[1]), (a[2], b[2], c[2])


def _inverse(matrix: Matrix) -> Matrix:
    a, b, c = matrix
    adjugate = _transpose((_cross(b, c), _cross(c, a), _cross(a, b)))
    determinant = dot(a, _cross(b, c))
    if abs(determinant) < 1e-12:
        raise ValueError("singular_color_matrix")
    x, y, z = adjugate
    return _scale(x, 1 / determinant), _scale(y, 1 / determinant), _scale(z, 1 / determinant)


class Space(StrEnum):
    BT709 = "bt709_srgb_primaries"
    P3D65 = "p3_d65"
    BT2020 = "bt2020"
    AP0 = "aces_ap0"
    AP1 = "aces_ap1"


@dataclass(frozen=True)
class Chromaticities:
    red: XY
    green: XY
    blue: XY
    white: XY
    reference: str


D65 = (.3127, .3290)
D60 = (.32168, .33767)
PRIMARIES = {
    Space.BT709: Chromaticities((.64, .33), (.30, .60), (.15, .06), D65, "ITU-R BT.709-6 and IEC sRGB primaries"),
    Space.P3D65: Chromaticities((.68, .32), (.265, .69), (.15, .06), D65, "Display P3 primaries and D65"),
    Space.BT2020: Chromaticities((.708, .292), (.170, .797), (.131, .046), D65, "ITU-R BT.2020-2"),
    Space.AP0: Chromaticities((.7347, .2653), (0., 1.), (.0001, -.0770), D60, "ACES2065-1 AP0"),
    Space.AP1: Chromaticities((.713, .293), (.165, .830), (.128, .044), D60, "ACEScg AP1"),
}
_BRADFORD: Matrix = ((.8951, .2664, -.1614), (-.7502, 1.7135, .0367), (.0389, -.0685, 1.0296))


def _xy_to_xyz(xy: XY) -> Triple:
    x, y = xy
    return x / y, 1., (1. - x - y) / y


def rgb_to_xyz_matrix(space: Space) -> Matrix:
    if type(space) is not Space:
        raise ValueError("known_rgb_primaries_required")
    item = PRIMARIES[space]
    primaries = _transpose((_xy_to_xyz(item.red), _xy_to_xyz(item.green), _xy_to_xyz(item.blue)))
    weights = apply(_inverse(primaries), _xy_to_xyz(item.white))
    r, g, b = _transpose(primaries)
    return _transpose((_scale(r, weights[0]), _scale(g, weights[1]), _scale(b, weights[2])))


class Adaptation(StrEnum):
    NONE = "none"
    BRADFORD = "bradford"


def convert_linear(rgb: Triple, source: Space, destination: Space, *, adaptation: Adaptation) -> Triple:
    """Convert primaries. Preserve out-of-gamut channels until an explicit gamut step."""
    vector(rgb)
    if type(adaptation) is not Adaptation or type(source) is not Space or type(destination) is not Space:
        raise ValueError("known_color_spaces_and_adaptation_required")
    if source is destination:
        return rgb
    xyz = apply(rgb_to_xyz_matrix(source), rgb)
    src, dst = PRIMARIES[source].white, PRIMARIES[destination].white
    if src != dst and adaptation is Adaptation.BRADFORD:
        before = apply(_BRADFORD, _xy_to_xyz(src))
        after = apply(_BRADFORD, _xy_to_xyz(dst))
        long, medium, short = apply(_BRADFORD, xyz)
        xyz = apply(_inverse(_BRADFORD), (long * after[0] / before[0], medium * after[1] / before[1],
                                         short * after[2] / before[2]))
    return apply(_inverse(rgb_to_xyz_matrix(destination)), xyz)


class Transfer(StrEnum):
    LINEAR = "linear"
    SRGB = "srgb"
    GAMMA22 = "gamma_2_2"
    GAMMA24 = "gamma_2_4"
    BT709_OETF = "bt709_oetf"
    PQ = "st2084_pq"
    HLG_OETF = "hlg_scene_oetf"


class Referent(StrEnum):
    SCENE = "scene_referred"
    DISPLAY = "display_referred"


class Scale(StrEnum):
    RELATIVE = "relative"
    NITS = "cd_m2"


@dataclass(frozen=True)
class RGBEncoding:
    space: Space
    transfer: Transfer
    referent: Referent
    scale: Scale

    def __post_init__(self) -> None:
        for value, cls in ((self.space, Space), (self.transfer, Transfer), (self.referent, Referent), (self.scale, Scale)):
            if type(value) is not cls:
                raise ValueError("complete_rgb_encoding_required")
        if self.transfer is Transfer.PQ and (self.referent is not Referent.DISPLAY or self.scale is not Scale.NITS):
            raise ValueError("pq_requires_display_referred_absolute_scale")
        if self.transfer in (Transfer.HLG_OETF, Transfer.BT709_OETF) and self.referent is not Referent.SCENE:
            raise ValueError("oetf_requires_scene_referred_signal")
        if self.transfer in (Transfer.SRGB, Transfer.GAMMA22, Transfer.GAMMA24) and self.referent is not Referent.DISPLAY:
            raise ValueError("display_transfer_requires_display_reference")
        if self.scale is Scale.NITS and (self.referent is not Referent.DISPLAY or self.transfer not in (Transfer.PQ, Transfer.LINEAR)):
            raise ValueError("unsupported_absolute_transfer_domain")


_M1, _M2 = 2610 / 16384, 2523 / 32
_C1, _C2, _C3 = 3424 / 4096, 2413 / 128, 2392 / 128
_HLG_A = .17883277
_HLG_B = 1 - 4 * _HLG_A
_HLG_C = .5 - _HLG_A * log(4 * _HLG_A)


def decode_transfer(code: float, transfer: Transfer) -> float:
    """Decode bounded code. PQ returns cd/m², HLG returns relative scene light."""
    number(code)
    if type(transfer) is not Transfer:
        raise ValueError("known_transfer_required")
    if transfer is Transfer.LINEAR:
        return code
    if not 0 <= code <= 1:
        raise ValueError("nonlinear_code_outside_unit_interval")
    if transfer is Transfer.SRGB:
        return code / 12.92 if code <= .04045 else ((code + .055) / 1.055)**2.4
    if transfer in (Transfer.GAMMA22, Transfer.GAMMA24):
        return code**(2.2 if transfer is Transfer.GAMMA22 else 2.4)
    if transfer is Transfer.BT709_OETF:
        return code / 4.5 if code < .081 else ((code + .099) / 1.099)**(1 / .45)
    if transfer is Transfer.HLG_OETF:
        return code**2 / 3 if code <= .5 else min(1., (exp((code - _HLG_C) / _HLG_A) + _HLG_B) / 12)
    power = code**(1 / _M2)
    return 10_000 * (max(power - _C1, 0) / (_C2 - _C3 * power))**(1 / _M1)


def encode_transfer(light: float, transfer: Transfer) -> float:
    number(light)
    if type(transfer) is not Transfer:
        raise ValueError("known_transfer_required")
    if transfer is Transfer.LINEAR:
        return light
    if transfer is Transfer.PQ:
        if not 0 <= light <= 10_000:
            raise ValueError("pq_luminance_outside_reference_domain")
        power = (light / 10_000)**_M1
        return ((_C1 + _C2 * power) / (1 + _C3 * power))**_M2
    if not 0 <= light <= 1:
        raise ValueError("relative_light_outside_unit_interval")
    if transfer is Transfer.SRGB:
        return 12.92 * light if light <= .0031308 else min(1., 1.055 * light**(1 / 2.4) - .055)
    if transfer in (Transfer.GAMMA22, Transfer.GAMMA24):
        return light**(1 / (2.2 if transfer is Transfer.GAMMA22 else 2.4))
    if transfer is Transfer.BT709_OETF:
        return 4.5 * light if light < .018 else min(1., 1.099 * light**.45 - .099)
    return sqrt(3 * light) if light <= 1 / 12 else min(1., _HLG_A * log(12 * light - _HLG_B) + _HLG_C)


class GamutPolicy(StrEnum):
    PRESERVE = "preserve_linear"
    REJECT = "reject"
    CLIP = "clip_channels"
    COMPRESS = "compress_toward_neutral"


@dataclass(frozen=True)
class Gamut:
    original: Triple
    values: Triple
    outside: tuple[int, ...]
    policy: GamutPolicy


def gamut_map(rgb: Triple, space: Space, policy: GamutPolicy, *, ceiling: float) -> Gamut:
    vector(rgb)
    number(ceiling)
    if type(policy) is not GamutPolicy or type(space) is not Space or ceiling <= 0:
        raise ValueError("explicit_gamut_policy_and_ceiling_required")
    # Normalize matrix roundoff at gamut boundaries only, without hiding real excursions.
    epsilon = 1e-12 * ceiling
    r, g, b = (0. if -epsilon <= value < 0 else ceiling if ceiling < value <= ceiling + epsilon else value for value in rgb)
    clean = r, g, b
    outside = tuple(i for i, x in enumerate(clean) if not 0 <= x <= ceiling)
    if not outside or policy is GamutPolicy.PRESERVE:
        return Gamut(rgb, clean, outside, policy)
    if policy is GamutPolicy.REJECT:
        raise ValueError("linear_rgb_outside_destination_cube")
    if policy is GamutPolicy.CLIP:
        result = tuple(min(ceiling, max(0., component)) for component in clean)
    else:
        neutral = min(ceiling, max(0., dot(rgb_to_xyz_matrix(space)[1], clean)))
        limits = [(ceiling - neutral) / (value - neutral) if value > ceiling else neutral / (neutral - value)
                  for value in clean if value < 0 or value > ceiling]
        factor = min(limits)
        result = tuple(min(ceiling, max(0., neutral + factor * (component - neutral))) for component in clean)
    return Gamut(rgb, (result[0], result[1], result[2]), outside, policy)


class Rendering(StrEnum):
    SCENE_SCALE = "scene_linear_scale"
    REFERENCE_WHITE = "display_reference_white"
    REINHARD = "reinhard_luminance"


@dataclass(frozen=True)
class RenderIntent:
    kind: Rendering
    parameter: float

    def __post_init__(self) -> None:
        number(self.parameter)
        if type(self.kind) is not Rendering or self.parameter <= 0:
            raise ValueError("explicit_rendering_intent_and_scale_required")


@dataclass(frozen=True)
class Conversion:
    encoded: Triple
    gamut: Gamut
    source: RGBEncoding
    destination: RGBEncoding
    adaptation: Adaptation
    rendering: RenderIntent | None


def _render(linear: Triple, source: RGBEncoding, destination: RGBEncoding, intent: RenderIntent | None) -> Triple:
    before = source.referent, source.scale
    after = destination.referent, destination.scale
    if before == after and intent is None:
        return linear
    if intent is None:
        raise ValueError("explicit_rendering_for_reference_or_scale_change_required")
    if (intent.kind is Rendering.SCENE_SCALE and before == (Referent.SCENE, Scale.RELATIVE)
            and after == (Referent.DISPLAY, Scale.RELATIVE)):
        return _scale(linear, intent.parameter)
    if before[0] is Referent.DISPLAY and after[0] is Referent.DISPLAY and before[1] is not after[1]:
        if intent.kind is Rendering.REFERENCE_WHITE:
            return _scale(linear, intent.parameter if after[1] is Scale.NITS else 1 / intent.parameter)
        if intent.kind is Rendering.REINHARD and before[1] is Scale.NITS:
            luma = dot(rgb_to_xyz_matrix(destination.space)[1], linear)
            if luma < 0:
                raise ValueError("negative_luminance_cannot_be_tone_mapped")
            # L/(W+L) with a chromaticity-preserving channel scale.
            return _scale(linear, 1 / (intent.parameter + luma))
    raise ValueError("unsupported_reference_or_scale_mapping")


def convert_rgb(rgb: Triple, source: RGBEncoding, destination: RGBEncoding, *, adaptation: Adaptation,
                gamut: GamutPolicy, ceiling: float, rendering: RenderIntent | None = None) -> Conversion:
    """Decode, convert primaries, apply a declared rendering intent, gamut-map and encode."""
    vector(rgb)
    if destination.transfer is not Transfer.LINEAR and ceiling > (10_000 if destination.scale is Scale.NITS else 1):
        raise ValueError("gamut_ceiling_exceeds_destination_transfer_domain")
    linear = tuple(decode_transfer(value, source.transfer) for value in rgb)
    converted = convert_linear((linear[0], linear[1], linear[2]), source.space, destination.space, adaptation=adaptation)
    result = gamut_map(_render(converted, source, destination, rendering), destination.space, gamut, ceiling=ceiling)
    encoded = tuple(encode_transfer(value, destination.transfer) for value in result.values)
    return Conversion((encoded[0], encoded[1], encoded[2]), result, source, destination, adaptation, rendering)
