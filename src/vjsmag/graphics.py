"""Typed interfaces for graphics scope, coordinates and render-pass planning."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import isfinite

from .lineage import text
from .signal_budget import positive
from .software import Environment, ReleaseKey, identifier


class Language(StrEnum):
    PYTHON = "python"
    RUST = "rust"
    CPP = "cpp"
    GLSL = "glsl"
    HLSL = "hlsl"
    WGSL = "wgsl"
    JAVASCRIPT = "javascript"
    TYPESCRIPT = "typescript"
    JAVA = "java"
    GRAPH = "visual_graph"
    CSHARP = "csharp"


class Technique(StrEnum):
    PARTICLES = "particles"
    NOISE = "noise"
    FEEDBACK = "feedback"
    RAY_MARCH = "ray_marching"
    SDF = "signed_distance_fields"
    TEXTURES = "procedural_textures"
    TYPE = "generative_typography"
    ANIMATION = "animation"
    GPU = "gpu_pipeline"
    PASSES = "render_passes"
    PERFORMANCE = "performance"


class Origin(StrEnum):
    TOP_LEFT = "top_left"
    BOTTOM_LEFT = "bottom_left"


class Depth(StrEnum):
    NEGATIVE_ONE_TO_ONE = "negative_one_to_one"
    ZERO_TO_ONE = "zero_to_one"


@dataclass(frozen=True)
class Extent:
    width: int
    height: int

    def __post_init__(self) -> None:
        if any(type(side) is not int or not 1 <= side <= 16384 for side in (self.width, self.height)):
            raise ValueError("invalid_raster_extent")

    @property
    def pixels(self) -> int:
        return self.width * self.height


def _coordinate(value: int | float | Fraction) -> None:
    if type(value) not in (int, float, Fraction) or not -1e12 <= value <= 1e12 or not isfinite(value):
        raise ValueError("finite_graphics_coordinate_required")


@dataclass(frozen=True)
class Coordinates:
    """Pixel indices always start at the top-left in the reference image."""

    fragment_origin: Origin
    ndc_depth: Depth
    clip_y_up: bool

    def __post_init__(self) -> None:
        if type(self.fragment_origin) is not Origin or type(self.ndc_depth) is not Depth or type(self.clip_y_up) is not bool:
            raise ValueError("explicit_coordinate_convention_required")

    def fragment_centre(self, x: int, y: int, raster: Extent) -> tuple[Fraction, Fraction]:
        if type(x) is not int or type(y) is not int or not (0 <= x < raster.width and 0 <= y < raster.height):
            raise ValueError("pixel_index_outside_raster")
        row = y if self.fragment_origin is Origin.TOP_LEFT else raster.height - 1 - y
        return Fraction(2 * x + 1, 2), Fraction(2 * row + 1, 2)

    def image_uv(self, x: int, y: int, raster: Extent) -> tuple[Fraction, Fraction]:
        px, py = self.fragment_centre(x, y, raster)
        if self.fragment_origin is Origin.BOTTOM_LEFT:
            py = raster.height - py
        return px / raster.width, py / raster.height

    def image_ndc(self, x: int, y: int, raster: Extent) -> tuple[Fraction, Fraction]:
        u, v = self.image_uv(x, y, raster)
        return 2 * u - 1, (1 - 2 * v if self.clip_y_up else 2 * v - 1)

    def window_depth(self, clip_z: int | float | Fraction, clip_w: int | float | Fraction) -> Fraction:
        _coordinate(clip_z)
        _coordinate(clip_w)
        if clip_w <= 0:
            raise ValueError("positive_clip_w_required")
        z = Fraction(str(clip_z)) / Fraction(str(clip_w))
        return (z + 1) / 2 if self.ndc_depth is Depth.NEGATIVE_ONE_TO_ONE else z


WEBGL = Coordinates(Origin.BOTTOM_LEFT, Depth.NEGATIVE_ONE_TO_ONE, True)
WEBGPU = Coordinates(Origin.TOP_LEFT, Depth.ZERO_TO_ONE, True)
VULKAN_POSITIVE_VIEWPORT = Coordinates(Origin.TOP_LEFT, Depth.ZERO_TO_ONE, False)


class Feature(StrEnum):
    COMPUTE = "compute"
    STORAGE_BUFFER = "storage_buffer"
    FLOAT_ATTACHMENT = "float_color_attachment"
    FLOAT_FILTER = "float_texture_filtering"
    SUBGROUP = "subgroups"
    GPU_TIMESTAMPS = "gpu_timestamp_query"


@dataclass(frozen=True)
class Scope:
    release: ReleaseKey
    environment: Environment
    backend: str
    shader_profile: str

    def __post_init__(self) -> None:
        for value in (self.backend, self.shader_profile):
            text(value, limit=128)
            if value.strip().casefold() in {"any", "unknown", "*", "unspecified"}:
                raise ValueError("exact_graphics_backend_and_profile_required")


@dataclass(frozen=True)
class Requirement:
    required: frozenset[Feature]
    extent: Extent

    def __post_init__(self) -> None:
        if type(self.required) is not frozenset or any(type(item) is not Feature for item in self.required):
            raise ValueError("invalid_graphics_requirements")


@dataclass(frozen=True)
class Capabilities:
    scope: Scope
    available: frozenset[Feature]
    unavailable: frozenset[Feature]
    max_texture_2d: int | None
    observation: str

    def __post_init__(self) -> None:
        for items in (self.available, self.unavailable):
            if type(items) is not frozenset or any(type(item) is not Feature for item in items):
                raise ValueError("invalid_observed_capabilities")
        if self.available & self.unavailable:
            raise ValueError("contradictory_capability_observation")
        if self.max_texture_2d is not None and (type(self.max_texture_2d) is not int
                                               or not 1 <= self.max_texture_2d <= 1_000_000):
            raise ValueError("invalid_observed_adapter_limit")
        text(self.observation, limit=256)


@dataclass(frozen=True)
class Portability:
    status: str
    reasons: tuple[str, ...]


def portability(scope: Scope, requirement: Requirement, adapter: Capabilities | None) -> Portability:
    if adapter is None or adapter.scope != scope:
        return Portability("unknown", ("exact_host_backend_or_adapter_unobserved",))
    blocked = sorted(str(item) for item in requirement.required & adapter.unavailable)
    unknown = sorted(str(item) for item in requirement.required - adapter.available - adapter.unavailable)
    limit = adapter.max_texture_2d
    if limit is None:
        unknown.append("texture_extent_limit_unobserved")
    elif max(requirement.extent.width, requirement.extent.height) > limit:
        blocked.append("texture_extent_exceeds_adapter_limit")
    if blocked:
        return Portability("incompatible_with_reported_limits", tuple(blocked))
    if unknown:
        return Portability("unknown", tuple(unknown))
    return Portability("eligible_for_backend_validation", ())


class Format(StrEnum):
    R8 = "r8unorm"
    RGBA8 = "rgba8unorm"
    RGBA16F = "rgba16float"
    DEPTH24 = "depth24"


_BYTES_PER_PIXEL = {Format.R8: 1, Format.RGBA8: 4, Format.RGBA16F: 8, Format.DEPTH24: 4}


@dataclass(frozen=True)
class Texture:
    id: str
    extent: Extent
    format: Format
    initialized: bool = False

    def __post_init__(self) -> None:
        identifier(self.id)
        if type(self.format) is not Format or type(self.initialized) is not bool:
            raise ValueError("invalid_texture_declaration")


class PassKind(StrEnum):
    DRAW = "draw"
    COMPUTE = "compute"


@dataclass(frozen=True)
class RenderPass:
    id: str
    kind: PassKind
    reads: tuple[str, ...]
    writes: tuple[str, ...]

    def __post_init__(self) -> None:
        identifier(self.id)
        if type(self.kind) is not PassKind or not self.writes:
            raise ValueError("invalid_render_pass")
        if len(set(self.reads)) != len(self.reads) or len(set(self.writes)) != len(self.writes):
            raise ValueError("duplicate_render_binding")
        for value in (*self.reads, *self.writes):
            identifier(value)


@dataclass(frozen=True)
class RenderGraph:
    textures: tuple[Texture, ...]
    passes: tuple[RenderPass, ...]

    def validate(self) -> int:
        """Check declared value dependencies. Return a nominal unaliased texture allocation."""
        if not 1 <= len(self.textures) <= 64 or not 1 <= len(self.passes) <= 32:
            raise ValueError("invalid_render_graph_size")
        known = {item.id for item in self.textures}
        if len(known) != len(self.textures) or len({item.id for item in self.passes}) != len(self.passes):
            raise ValueError("duplicate_graph_resource_or_pass")
        ready = {item.id for item in self.textures if item.initialized}
        for stage in self.passes:
            reads, writes = set(stage.reads), set(stage.writes)
            if reads & writes:
                raise ValueError("render_pass_read_write_alias")
            if (reads | writes) - known:
                raise ValueError("unknown_graph_resource")
            if reads - ready:
                raise ValueError("render_pass_read_before_write")
            ready.update(writes)
        return sum(item.extent.pixels * _BYTES_PER_PIXEL[item.format] for item in self.textures)


def frame_budget_ms(rate_hz: int | Fraction) -> Fraction:
    return 1000 / positive(rate_hz)
