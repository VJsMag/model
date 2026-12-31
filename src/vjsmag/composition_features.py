"""Deterministic raster measurements. Values describe samples, not the physical scene."""

from collections import Counter, deque
from colorsys import rgb_to_hsv
from dataclasses import dataclass
from itertools import groupby
from math import ceil, sqrt

from .color_math import Transfer, decode_transfer
from .composition_types import Metric, Raster, Region, SAMPLE_EDGE

RGB = tuple[int, int, int]
_LINEAR = tuple(decode_transfer(value / 255, Transfer.SRGB) for value in range(256))


def _difference(a: RGB, b: RGB) -> float:
    return sum(abs(left - right) for left, right in zip(a, b, strict=True)) / 765


def sample(raster: Raster) -> Raster:
    scale = min(1.0, SAMPLE_EDGE / max(raster.width, raster.height))
    width, height = max(1, round(raster.width * scale)), max(1, round(raster.height * scale))
    if (width, height) == (raster.width, raster.height):
        return raster
    x_edges = [i * raster.width // width for i in range(width + 1)]
    y_edges = [i * raster.height // height for i in range(height + 1)]
    stride = raster.width * 3
    result = bytearray()
    for y0, y1 in zip(y_edges, y_edges[1:]):
        for x0, x1 in zip(x_edges, x_edges[1:]):
            channels = [0, 0, 0]
            for y in range(y0, y1):
                begin, end = y * stride + x0 * 3, y * stride + x1 * 3
                for c in range(3):
                    channels[c] += sum(raster.rgb[begin + c:end:3])
            count = (x1 - x0) * (y1 - y0)
            result.extend((value + count // 2) // count for value in channels)
    return Raster(width, height, bytes(result))


def _pixels(raster: Raster) -> tuple[RGB, ...]:
    raw = raster.rgb
    return tuple(zip(raw[0::3], raw[1::3], raw[2::3], strict=True))


def _border(width: int, height: int) -> tuple[int, ...]:
    return tuple(dict.fromkeys((*range(width), *range((height - 1) * width, height * width),
                               *range(0, width * height, width), *range(width - 1, width * height, width))))


def _neighbors(index: int, width: int, height: int) -> tuple[int, ...]:
    y, x = divmod(index, width)
    return tuple(j for j in (index - 1 if x else -1, index + 1 if x < width - 1 else -1,
                             index - width if y else -1, index + width if y < height - 1 else -1) if j >= 0)


def _quiet_fraction(quiet: tuple[bool, ...], border: tuple[int, ...], width: int, height: int) -> float:
    queue = deque(i for i in border if quiet[i])
    seen = set(queue)
    while queue:
        for index in _neighbors(queue.popleft(), width, height):
            if quiet[index] and index not in seen:
                queue.append(index)
                seen.add(index)
    return len(seen) / len(quiet)


def _period(profile: list[float]) -> tuple[float, int | None]:
    n = len(profile)
    mean = sum(profile) / n
    centered = [value - mean for value in profile]
    if n < 12 or sum(value * value for value in centered) / n < .0025:
        return 0., None
    scores = [1.]
    for lag in range(1, n // 3 + 2):
        pairs = tuple(zip(centered, centered[lag:]))
        dot = sum(a * b for a, b in pairs)
        denom = sqrt(sum(a * a for a, _ in pairs) * sum(b * b for _, b in pairs))
        scores.append(max(-1., min(1., dot / denom)) if denom else 0.)
    peaks = [(scores[lag], lag) for lag in range(3, len(scores) - 1) if scores[lag] >= .50
             and scores[lag - 1] < scores[lag] >= scores[lag + 1] and min(scores[1:lag]) <= .20]
    return max(peaks, key=lambda item: (round(item[0], 6), -item[1])) if peaks else (0., None)


def _layers(pixels: tuple[RGB, ...], width: int, height: int) -> int:
    if min(width, height) < 12:
        return 0
    cx, cy = width // 2, height // 2
    rays = (
        tuple(cy * width + x for x in range(cx, -1, -1)),
        tuple(cy * width + x for x in range(cx, width)),
        tuple(y * width + cx for y in range(cy, -1, -1)),
        tuple(y * width + cx for y in range(cy, height)),
    )
    runs = []
    for ray in rays:
        colors = (tuple(value // 32 for value in pixels[index]) for index in ray)
        runs.append([color for color, group in groupby(colors) if len(tuple(group)) >= 2])
    seen = set()
    for tones in zip(*runs):
        if len(set(tones)) != 1 or tones[0] in seen:
            break
        seen.add(tones[0])
    return len(seen)


def _palette(pixels: tuple[RGB, ...]) -> tuple[int | None, int | None, float, float, int | None]:
    hues: Counter[int] = Counter()
    for pixel in pixels:
        hue, saturation, val = rgb_to_hsv(*(value / 255 for value in pixel))
        if saturation >= .25 and val >= .15:
            hues[round(hue * 12) % 12] += 1
    ranked = sorted(hues, key=lambda key: (-hues[key], key))
    first = ranked[0] if ranked else None
    second = ranked[1] if len(ranked) > 1 else None
    gap = abs(first - second) if first is not None and second is not None else None
    return (None if first is None else first * 30, None if second is None else second * 30,
            0. if first is None else hues[first] / len(pixels), 0. if second is None else hues[second] / len(pixels),
            min(gap, 12 - gap) * 30 if gap is not None else None)


def _f(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


@dataclass(frozen=True)
class Features:
    sampled: Raster
    metrics: tuple[Metric, ...]


def measure(raster: Raster) -> Features:
    sampled = sample(raster)
    width, height = sampled.width, sampled.height
    pixels = _pixels(sampled)
    size = len(pixels)
    lum = [.2126 * _LINEAR[r] + .7152 * _LINEAR[g] + .0722 * _LINEAR[b] for r, g, b in pixels]
    ranked = sorted(lum)
    span = ranked[round((size - 1) * .95)] - ranked[round((size - 1) * .05)]
    border = _border(width, height)
    bins = Counter(tuple(value // 16 for value in pixels[i]) for i in border)
    dominant, _ = bins.most_common(1)[0]
    backing = tuple(pixels[i] for i in border if tuple(value // 16 for value in pixels[i]) == dominant)
    red, green, blue = (sum(channel) // len(channel) for channel in zip(*backing, strict=True))
    bg = red, green, blue
    distances = [_difference(pixel, bg) for pixel in pixels]
    tiles = [0.] * 9
    x_profile, y_profile = [0.] * width, [0.] * height
    weight = cx = cy = left = upper = 0.
    edge_total = 0.
    samples = strong = aligned = 0
    quiet = []
    for i, pixel in enumerate(pixels):
        y, x = divmod(i, width)
        dx = _difference(pixel, pixels[i + 1]) if x < width - 1 else 0.
        dy = _difference(pixel, pixels[i + width]) if y < height - 1 else 0.
        edge = max(dx, dy)
        x_profile[x] += dx
        y_profile[y] += dy
        if edge > .08:
            strong += 1
            aligned += min(dx, dy) <= .25 * edge
        quiet.append(distances[i] <= .065 and edge <= .065)
        mass = max(0., distances[i] - .065) + (dx + dy) / 2
        weight += mass
        cx += (x + .5) / width * mass
        cy += (y + .5) / height * mass
        left += mass if 2 * x + 1 < width else mass / 2 if 2 * x + 1 == width else 0.
        upper += mass if 2 * y + 1 < height else mass / 2 if 2 * y + 1 == height else 0.
        tiles[y * 3 // height * 3 + x * 3 // width] += mass
        edge_total += dx + dy
        samples += (x < width - 1) + (y < height - 1)
    peak = max(range(9), key=lambda i: tiles[i])
    tile_y, tile_x = divmod(peak, 3)
    region = (Region(ceil(tile_x * width / 3) * raster.width // width,
                     ceil(tile_y * height / 3) * raster.height // height,
                     ceil((tile_x + 1) * width / 3) * raster.width // width,
                     ceil((tile_y + 1) * height / 3) * raster.height // height) if weight else None)
    x_error = sum(_difference(pixel, pixels[i // width * width + width - 1 - i % width])
                  for i, pixel in enumerate(pixels)) / size
    y_error = sum(_difference(pixel, pixels[(height - 1 - i // width) * width + i % width])
                  for i, pixel in enumerate(pixels)) / size
    x_period, x_lag = max(
        (_period([sum(lum[x::width]) / height for x in range(width)]),
         _period([energy / height for energy in x_profile])), key=lambda row: row[0],
    )
    y_period, y_lag = max(
        (_period([sum(lum[y * width:(y + 1) * width]) / width for y in range(height)]),
         _period([energy / width for energy in y_profile])), key=lambda row: row[0],
    )
    hue1, hue2, share1, share2, gap = _palette(pixels)
    return Features(sampled, (
        Metric("luminance_p05_p95", _f(span), "relative_linear_light"),
        Metric("luminance_full_span", _f(ranked[-1] - ranked[0]), "relative_linear_light"),
        Metric("centroid_x", _f(cx / weight if weight else None), "frame_width_fraction"),
        Metric("centroid_y", _f(cy / weight if weight else None), "frame_height_fraction"),
        Metric("left_activity", _f(left / weight if weight else None), "activity_fraction"),
        Metric("right_activity", _f(1 - left / weight if weight else None), "activity_fraction"),
        Metric("upper_activity", _f(upper / weight if weight else None), "activity_fraction"),
        Metric("lower_activity", _f(1 - upper / weight if weight else None), "activity_fraction"),
        Metric("left_right_mirror_error", _f(x_error), "mean_rgb_code_difference"),
        Metric("top_bottom_mirror_error", _f(y_error), "mean_rgb_code_difference"),
        Metric("border_quiet_share", _f(_quiet_fraction(tuple(quiet), border, width, height)), "area_fraction"),
        Metric("edge_mean", _f(edge_total / samples if samples else 0.), "mean_rgb_code_difference"),
        Metric("edge_share", _f(strong / size), "area_fraction"),
        Metric("axial_edge_share", _f(aligned / strong if strong else None), "edge_fraction"),
        Metric("peak_tile_share", _f(tiles[peak] / weight if weight else None), "activity_fraction", region),
        Metric("x_repeat", _f(x_period), "profile_correlation"),
        Metric("y_repeat", _f(y_period), "profile_correlation"),
        Metric("x_period", _f(x_lag / width if x_lag else None), "frame_width_fraction"),
        Metric("y_period", _f(y_lag / height if y_lag else None), "frame_height_fraction"),
        Metric("shared_radial_bands", _layers(pixels, width, height), "tone_runs"),
        Metric("dominant_hue", hue1, "hsv_degrees"),
        Metric("secondary_hue", hue2, "hsv_degrees"),
        Metric("dominant_hue_share", _f(share1), "area_fraction"),
        Metric("secondary_hue_share", _f(share2), "area_fraction"),
        Metric("hue_separation", gap, "hsv_degrees"),
    ))


def compare(first: Features, second: Features) -> tuple[Metric, ...]:
    a, b = first.sampled, second.sampled
    if (a.width, a.height) != (b.width, b.height):
        raise ValueError("composition_sample_shape_changed")
    differences = [_difference(left, right) for left, right in zip(_pixels(a), _pixels(b), strict=True)]
    earlier = {metric.id: metric.value for metric in first.metrics}
    later = {metric.id: metric.value for metric in second.metrics}
    shifts = []
    for axis, unit in (("x", "frame_width_fraction"), ("y", "frame_height_fraction")):
        old, new = earlier[f"centroid_{axis}"], later[f"centroid_{axis}"]
        shifts.append(Metric(f"activity_centroid_delta_{axis}", _f(new - old)
                             if isinstance(old, (int, float)) and isinstance(new, (int, float)) else None, unit))
    return (
        Metric("mean_frame_change", _f(sum(differences) / len(differences)), "mean_rgb_code_difference"),
        Metric("changed_area", _f(sum(value >= .10 for value in differences) / len(differences)), "area_fraction"),
        *shifts,
    )
