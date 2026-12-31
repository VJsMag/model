"""A bounded interpreter for built-in synthetic scenes. No source or I/O capabilities."""

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from hashlib import sha256
from math import ceil, hypot
import platform
from time import perf_counter_ns

from .graphics import Extent, Format, PassKind, RenderGraph, RenderPass, Texture
from .lineage import text
from .signal_budget import positive


class Scene(StrEnum):
    CHECKER = "coordinate_checker"
    PARTICLES = "particles"
    NOISE = "noise_texture"
    FEEDBACK = "feedback"
    RAY_MARCH = "sphere_ray_march"
    TYPE = "bitmap_type"
    ANIMATION = "fixed_step_animation"
    PASSES = "two_pass_composite"


@dataclass(frozen=True)
class Workload:
    scene: Scene
    extent: Extent
    frames: int
    seed: int
    ray_steps: int = 24

    def __post_init__(self) -> None:
        if (type(self.scene) is not Scene or type(self.extent) is not Extent
                or not 8 <= min(self.extent.width, self.extent.height)
                or max(self.extent.width, self.extent.height) > 64
                or type(self.frames) is not int or not 1 <= self.frames <= 24
                or type(self.seed) is not int or not 0 <= self.seed < 2**32
                or type(self.ray_steps) is not int or not 1 <= self.ray_steps <= 48):
            raise ValueError("bounded_synthetic_workload_required")


@dataclass(frozen=True)
class FrameWork:
    pixel_writes: int
    distance_evaluations: int = 0
    particle_updates: int = 0
    noise_lattice_corners: int = 0


@dataclass(frozen=True)
class Result:
    workload: Workload
    frame_sha256: tuple[str, ...]
    work: tuple[FrameWork, ...]
    final_pixels: bytes
    status: str = "cpu_reference_only"

    def pixel(self, x: int, y: int) -> int:
        raster = self.workload.extent
        if not (type(x) is int and type(y) is int and 0 <= x < raster.width and 0 <= y < raster.height):
            raise ValueError("pixel_index_outside_raster")
        return self.final_pixels[y * raster.width + x]


def _hash(seed: int, x: int, y: int) -> int:
    value = (seed ^ (x * 0x9E3779B1) ^ (y * 0x85EBCA77)) & 0xFFFFFFFF
    value = ((value ^ (value >> 16)) * 0x7FEB352D) & 0xFFFFFFFF
    value = ((value ^ (value >> 15)) * 0x846CA68B) & 0xFFFFFFFF
    return (value ^ (value >> 16)) & 0xFF


def _octave(seed: int, x: int, y: int, raster: Extent, cells: int) -> float:
    x0, f = divmod((x + .5) * cells / raster.width, 1)
    y0, g = divmod((y + .5) * cells / raster.height, 1)
    f, g = f * f * (3 - 2 * f), g * g * (3 - 2 * g)
    i, j = int(x0), int(y0)
    upper = _hash(seed, i, j) * (1 - f) + _hash(seed, (i + 1) % cells, j) * f
    lower = _hash(seed, i, (j + 1) % cells) * (1 - f) + _hash(seed, (i + 1) % cells, (j + 1) % cells) * f
    return upper * (1 - g) + lower * g


def _texture(seed: int, x: int, y: int, raster: Extent) -> int:
    return round((_octave(seed, x, y, raster, 3) * 2 + _octave(seed, x, y, raster, 6)) / 3)


def _distance(x: float, y: float, z: float) -> float:
    return hypot(x, y, z) - .55


def sphere_distance(x: float, y: float, z: float) -> float:
    """Signed distance to a centred sphere of radius 0.55 scene units."""
    return _distance(x, y, z)


def _ray_frame(raster: Extent, limit: int) -> tuple[bytes, FrameWork]:
    image = bytearray(raster.pixels)
    samples = 0
    for y in range(raster.height):
        fy = (raster.height - 2 * y - 1) / raster.height
        for x in range(raster.width):
            fx = (2 * x + 1 - raster.width) / raster.height
            travel = 0.
            for _ in range(limit):
                samples += 1
                z = -2. + travel
                distance = _distance(fx, fy, z)
                if distance <= .001:
                    image[y * raster.width + x] = round(100 + 155 * min(1., -z / .55))
                    break
                travel += distance
                if travel > 4.:
                    break
    return bytes(image), FrameWork(raster.pixels, distance_evaluations=samples)


_MARK = (
    "10001",
    "10001",
    "01010",
    "01010",
    "00100",
    "00100",
    "00100",
)


def _pixel_frame(config: Workload, frame: int, previous: bytes) -> tuple[bytes, FrameWork]:
    raster = config.extent
    w, h = raster.width, raster.height
    image = bytearray(raster.pixels)
    if config.scene is Scene.RAY_MARCH:
        return _ray_frame(raster, config.ray_steps)
    if config.scene is Scene.NOISE:
        pixels = bytes(_texture(config.seed, x, y, raster) for y in range(h) for x in range(w))
        return pixels, FrameWork(raster.pixels, noise_lattice_corners=8 * raster.pixels)
    if config.scene is Scene.CHECKER:
        pixels = bytes(255 if 2 * x + 1 < w and 2 * y + 1 < h else 0 for y in range(h) for x in range(w))
        return pixels, FrameWork(raster.pixels)
    if config.scene is Scene.PARTICLES:
        for index in range(16):
            sx, sy = _hash(config.seed, index, 0), _hash(config.seed, index, 1)
            x, y = (sx + frame * (1 + sx % 3)) % w, (sy + frame * (1 + sy % 2)) % h
            offset = y * w + x
            image[offset] = min(255, image[offset] + 112)
        return bytes(image), FrameWork(raster.pixels + 16, particle_updates=16)
    if config.scene is Scene.FEEDBACK:
        image = bytearray(value * 3 // 4 for value in previous)
        image[(h // 2) * w + frame % w] = 255
        return bytes(image), FrameWork(raster.pixels + 1)
    if config.scene is Scene.TYPE:
        left = ((w - 5) // 2 + frame + config.seed % 3) % (w - 4)
        for y, row in enumerate(_MARK):
            for x, bit in enumerate(row):
                if bit == "1":
                    image[(y + (h - 7) // 2) * w + x + left] = 255
        return bytes(image), FrameWork(raster.pixels + 11)
    if config.scene is Scene.ANIMATION:
        x = (frame * 2) % (w - 2)
        for y in (h // 2, h // 2 + 1):
            image[y * w + x:y * w + x + 2] = b"\xff\xff"
        return bytes(image), FrameWork(raster.pixels + 4)
    if config.scene is Scene.PASSES:
        gradient = bytes((255 * x) // (w - 1) for _ in range(h) for x in range(w))
        return bytes(255 - value for value in gradient), FrameWork(raster.pixels * 2)
    raise ValueError("unknown_synthetic_scene")


def graph_for(scene: Scene, extent: Extent, *, odd: bool = False) -> RenderGraph:
    """Render graph declaration for the equivalent reference resource dependencies."""
    if type(scene) is not Scene:
        raise ValueError("unknown_synthetic_scene")
    final = Texture("final", extent, Format.R8)
    if scene is Scene.FEEDBACK:
        prev, current = ("history_b", "history_a") if odd else ("history_a", "history_b")
        return RenderGraph((Texture(prev, extent, Format.R8, initialized=True), Texture(current, extent, Format.R8), final),
                           (RenderPass("feedback", PassKind.DRAW, (prev,), (current,)),
                            RenderPass("present", PassKind.DRAW, (current,), ("final",))))
    if scene is Scene.PASSES:
        return RenderGraph((Texture("gradient", extent, Format.R8), final),
                           (RenderPass("generate", PassKind.DRAW, (), ("gradient",)),
                            RenderPass("invert", PassKind.DRAW, ("gradient",), ("final",))))
    return RenderGraph((final,), (RenderPass("generate", PassKind.DRAW, (), ("final",)),))


def _frames(config: Workload, *, timing: bool) -> Iterator[tuple[bytes, FrameWork, int]]:
    if type(config) is not Workload:
        raise ValueError("own_workload_declaration_required")
    previous = bytes(config.extent.pixels)
    graph_for(config.scene, config.extent).validate()
    if config.scene is Scene.FEEDBACK:
        graph_for(config.scene, config.extent, odd=True).validate()
    for frame in range(config.frames):
        tick = perf_counter_ns() if timing else 0
        pixels, work = _pixel_frame(config, frame, previous)
        duration = perf_counter_ns() - tick if timing else 0
        previous = pixels
        yield pixels, work, duration


def run_reference(config: Workload) -> Result:
    """Dispatch only built-in bounded operations. Inputs cannot supply executable source or callbacks."""
    frames, work, _ = zip(*_frames(config, timing=False), strict=True)
    return Result(config, tuple(sha256(frame).hexdigest() for frame in frames), work, frames[-1])


@dataclass(frozen=True)
class TimingScope:
    workload: Workload
    clock_basis: str
    runner: str
    machine: str
    warmup_runs: int

    def __post_init__(self) -> None:
        for label in (self.clock_basis, self.runner, self.machine):
            text(label, limit=256)
        if type(self.warmup_runs) is not int or not 0 <= self.warmup_runs <= 3:
            raise ValueError("invalid_reference_warmup")


@dataclass(frozen=True)
class FrameTimes:
    scope: TimingScope
    samples_ns: tuple[int, ...]

    def __post_init__(self) -> None:
        if (type(self.samples_ns) is not tuple or not 1 <= len(self.samples_ns) <= 144
                or any(type(sample) is not int or not 0 < sample <= 10**12 for sample in self.samples_ns)):
            raise ValueError("invalid_frame_time_samples")

    def percentile_ns(self, percentile: Fraction) -> int:
        if not 0 < percentile <= 1:
            raise ValueError("percentile_out_of_range")
        return sorted(self.samples_ns)[ceil(len(self.samples_ns) * percentile) - 1]


def measure_reference(config: Workload, *, machine: str, repetitions: int = 3, warmup_runs: int = 1) -> FrameTimes:
    if type(repetitions) is not int or not 1 <= repetitions <= 6:
        raise ValueError("invalid_reference_repetitions")
    scope = TimingScope(config, "cpu_kernel_wall_ns", f"{platform.python_implementation()} {platform.python_version()}",
                        machine, warmup_runs)
    for _ in range(warmup_runs):
        tuple(_frames(config, timing=False))
    result = tuple(max(1, elapsed) for _ in range(repetitions) for _, _, elapsed in _frames(config, timing=True))
    return FrameTimes(scope, result)


@dataclass(frozen=True)
class Comparison:
    status: str
    baseline_p95_ns: int | None
    candidate_p95_ns: int | None
    relative_change: Fraction | None
    frame_budget_ns: Fraction
    budget_exceeded: bool | None


def compare_frames(baseline: FrameTimes, candidate: FrameTimes, *, rate_hz: int | Fraction,
                   tolerance: Fraction = Fraction(1, 10)) -> Comparison:
    budget = 1_000_000_000 / positive(rate_hz)
    if type(tolerance) is not Fraction or tolerance < 0:
        raise ValueError("invalid_regression_tolerance")
    if baseline.scope != candidate.scope or len(baseline.samples_ns) != len(candidate.samples_ns):
        return Comparison("incomparable", None, None, None, budget, None)
    a, b = (record.percentile_ns(Fraction(95, 100)) for record in (baseline, candidate))
    change = Fraction(b - a, a)
    return Comparison("p95_regressed" if change > tolerance else "within_p95_regression_tolerance",
                      a, b, change, budget, b > budget)
