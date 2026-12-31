"""Bounded reference scaling, centered chroma sampling, LUTs and frame cadence."""

from dataclasses import asdict, dataclass
from enum import StrEnum
from fractions import Fraction
from hashlib import sha256
import json
from math import ceil, floor

from .color_math import RGBEncoding, Triple, decode_transfer, encode_transfer, number, vector
from .color_signal import Siting
from .signal_budget import Sampling, positive


@dataclass(frozen=True)
class Extent:
    width: int
    height: int

    def __post_init__(self) -> None:
        if any(type(size) is not int or not 1 <= size <= 256 for size in (self.width, self.height)):
            raise ValueError("bounded_image_extent_required")


@dataclass(frozen=True)
class Plane:
    extent: Extent
    values: tuple[float, ...]

    def __post_init__(self) -> None:
        if type(self.values) is not tuple or len(self.values) != self.extent.width * self.extent.height:
            raise ValueError("plane_length_does_not_match_extent")
        for value in self.values:
            number(value)


class Resample(StrEnum):
    BILINEAR = "bilinear_centres"
    BOX = "area_box_downsample"


def _sample(source: Plane, x: int, y: int) -> float:
    return source.values[y * source.extent.width + x]


def _lerp(a: float, b: float, factor: float) -> float:
    return a + (b - a) * factor


def _bilinear(source: Plane, x: float, y: float) -> float:
    x = max(0., min(x, source.extent.width - 1))
    y = max(0., min(y, source.extent.height - 1))
    x0, y0 = floor(x), floor(y)
    x1, y1 = min(x0 + 1, source.extent.width - 1), min(y0 + 1, source.extent.height - 1)
    return _lerp(_lerp(_sample(source, x0, y0), _sample(source, x1, y0), x - x0),
                 _lerp(_sample(source, x0, y1), _sample(source, x1, y1), x - x0), y - y0)


def _area(source: Plane, x: int, y: int, scale_x: float, scale_y: float) -> float:
    left, top = x * scale_x, y * scale_y
    right = min((x + 1) * scale_x, source.extent.width)
    bottom = min((y + 1) * scale_y, source.extent.height)
    total = 0.
    for row in range(floor(top), ceil(bottom)):
        for col in range(floor(left), ceil(right)):
            cover_x = min(right, col + 1) - max(left, col)
            cover_y = min(bottom, row + 1) - max(top, row)
            total += _sample(source, col, row) * cover_x * cover_y
    return total / ((right - left) * (bottom - top))


def scale_plane(source: Plane, destination: Extent, filter: Resample) -> Plane:
    sx, sy = source.extent.width / destination.width, source.extent.height / destination.height
    if filter is Resample.BILINEAR:
        pixels = tuple(_bilinear(source, (x + .5) * sx - .5, (y + .5) * sy - .5)
                       for y in range(destination.height) for x in range(destination.width))
    elif filter is Resample.BOX and sx >= 1 and sy >= 1:
        pixels = tuple(_area(source, x, y, sx, sy) for y in range(destination.height) for x in range(destination.width))
    else:
        raise ValueError("area_box_requires_downsample_on_both_axes")
    return Plane(destination, pixels)


class FilterDomain(StrEnum):
    LINEAR = "linear_light"
    CODE = "nonlinear_code"


def scale_rgb(planes: tuple[Plane, Plane, Plane], encoding: RGBEncoding, destination: Extent, *,
              filter: Resample, domain: FilterDomain) -> tuple[Plane, Plane, Plane]:
    if len(planes) != 3 or len({plane.extent for plane in planes}) != 1 or type(domain) is not FilterDomain:
        raise ValueError("coincident_rgb_planes_and_filter_domain_required")
    result = []
    for plane in planes:
        if domain is FilterDomain.LINEAR:
            working = Plane(plane.extent, tuple(decode_transfer(value, encoding.transfer) for value in plane.values))
            output = scale_plane(working, destination, filter)
            result.append(Plane(destination, tuple(encode_transfer(value, encoding.transfer) for value in output.values)))
        else:
            result.append(scale_plane(plane, destination, filter))
    return result[0], result[1], result[2]


def _chroma_extent(extent: Extent, sampling: Sampling, siting: Siting | None) -> Extent:
    if sampling is Sampling.YUV_444 and siting is None:
        return extent
    if sampling not in (Sampling.YUV_422, Sampling.YUV_420) or siting is not Siting.CENTER:
        raise ValueError("reference_chroma_supports_444_or_centered_422_420")
    vertical = 2 if sampling is Sampling.YUV_420 else 1
    if extent.width % 2 or extent.height % vertical:
        raise ValueError("chroma_resolution_requires_divisible_extent")
    return Extent(extent.width // 2, extent.height // vertical)


@dataclass(frozen=True)
class ChromaPlanes:
    y: Plane
    cb: Plane
    cr: Plane
    sampling: Sampling
    siting: Siting | None

    def __post_init__(self) -> None:
        expected = _chroma_extent(self.y.extent, self.sampling, self.siting)
        if self.cb.extent != expected or self.cr.extent != expected:
            raise ValueError("chroma_plane_extents_disagree_with_sampling")

    def reconstruct(self) -> tuple[Plane, Plane, Plane]:
        """Centered bilinear reconstruction with edge extension."""
        return (self.y, scale_plane(self.cb, self.y.extent, Resample.BILINEAR),
                scale_plane(self.cr, self.y.extent, Resample.BILINEAR))


def subsample_chroma(y: Plane, cb: Plane, cr: Plane, *, sampling: Sampling, siting: Siting | None) -> ChromaPlanes:
    """Apply a centered area average to Cb and Cr. Preserve the full luma grid."""
    if cb.extent != y.extent or cr.extent != y.extent:
        raise ValueError("input_chroma_requires_full_resolution")
    extent = _chroma_extent(y.extent, sampling, siting)
    return ChromaPlanes(y, scale_plane(cb, extent, Resample.BOX), scale_plane(cr, extent, Resample.BOX), sampling, siting)


class LutKind(StrEnum):
    ONE_D = "1d_channel_curves"
    THREE_D = "3d_trilinear_r_fastest"


@dataclass(frozen=True)
class LutTable:
    kind: LutKind
    size: int
    domain_min: Triple
    domain_max: Triple
    values: tuple[Triple, ...]
    before: RGBEncoding
    after: RGBEncoding

    def __post_init__(self) -> None:
        if type(self.kind) is not LutKind or type(self.size) is not int:
            raise ValueError("invalid_reference_lut_shape")
        max_size = 4096 if self.kind is LutKind.ONE_D else 33
        if not 2 <= self.size <= max_size or type(self.values) is not tuple:
            raise ValueError("reference_lut_exceeds_bounds")
        expected = self.size if self.kind is LutKind.ONE_D else self.size**3
        if len(self.values) != expected:
            raise ValueError("invalid_reference_lut_shape")
        vector(self.domain_min)
        vector(self.domain_max)
        if any(lo >= hi for lo, hi in zip(self.domain_min, self.domain_max, strict=True)):
            raise ValueError("empty_lut_domain")
        for item in self.values:
            vector(item)

    @property
    def digest(self) -> str:
        data = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), allow_nan=False)
        return sha256(data.encode("utf-8")).hexdigest()

    def apply(self, encoded: Triple, *, expected_digest: str, clamp_domain: bool) -> Triple:
        """Evaluate only the pinned numerical table with an explicit input-domain policy."""
        vector(encoded)
        if expected_digest != self.digest:
            raise ValueError("lut_table_digest_mismatch")
        if type(clamp_domain) is not bool:
            raise ValueError("explicit_lut_domain_policy_required")
        coords = []
        for value, lo, hi in zip(encoded, self.domain_min, self.domain_max, strict=True):
            if not lo <= value <= hi and not clamp_domain:
                raise ValueError("lut_input_outside_domain")
            coords.append((min(hi, max(lo, value)) - lo) / (hi - lo) * (self.size - 1))
        base = tuple(min(floor(value), self.size - 2) for value in coords)
        weights = tuple(value - cell for value, cell in zip(coords, base, strict=True))
        channels: list[float] = []
        if self.kind is LutKind.ONE_D:
            channels.extend(_lerp(self.values[index][channel], self.values[index + 1][channel], weights[channel])
                            for channel, index in enumerate(base))
        else:
            size = self.size
            red, green, blue = base
            positions = tuple(red + dr + size * (green + dg + size * (blue + db))
                              for db in range(2) for dg in range(2) for dr in range(2))
            for ch in range(3):
                red_lines = tuple(_lerp(self.values[positions[index]][ch], self.values[positions[index + 1]][ch],
                                        weights[0]) for index in range(0, 8, 2))
                channels.append(_lerp(_lerp(red_lines[0], red_lines[1], weights[1]),
                                      _lerp(red_lines[2], red_lines[3], weights[1]), weights[2]))
        return channels[0], channels[1], channels[2]


class DurationRounding(StrEnum):
    EXACT = "exact"
    COVER = "cover_duration"
    COMPLETE = "complete_frames"


@dataclass(frozen=True)
class CadencePlan:
    source_indices: tuple[int, ...]
    dropped_source_frames: int
    repeated_source_uses: int
    duration_delta_s: Fraction


def plan_cadence(source_frames: int, source_fps: int | Fraction, destination_fps: int | Fraction, *,
                 rounding: DurationRounding) -> CadencePlan:
    """Sample source-frame intervals at destination centres. No frame interpolation."""
    if (type(source_frames) is not int or not 1 <= source_frames <= 100_000
            or type(rounding) is not DurationRounding):
        raise ValueError("bounded_frame_count_and_explicit_cadence_rounding_required")
    source_rate, dest_rate = positive(source_fps), positive(destination_fps)
    duration = source_frames / source_rate
    expected = duration * dest_rate
    if rounding is DurationRounding.EXACT and expected.denominator != 1:
        raise ValueError("cadence_duration_requires_fractional_frame")
    count = ceil(expected) if rounding is DurationRounding.COVER else floor(expected)
    if not 1 <= count <= 100_000:
        raise ValueError("cadence_output_exceeds_bounds_or_is_empty")
    indices = tuple(min(source_frames - 1, floor(Fraction(2 * index + 1, 2) * source_rate / dest_rate))
                    for index in range(count))
    unique = len(set(indices))
    return CadencePlan(indices, source_frames - unique, count - unique, count / dest_rate - duration)
