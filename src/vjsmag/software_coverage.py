"""Curated source leads and coverage states. No vendor capability is seeded here."""

from dataclasses import dataclass
from enum import StrEnum

from .software import Edition, Label, Product, public_url


class CoverageState(StrEnum):
    SEED_PENDING = "seed_primary_release_pending"
    QUEUED = "queued_for_primary_review"


@dataclass(frozen=True)
class Coverage:
    product: Product
    priority: int
    state: CoverageState
    primary_lead: str | None
    question: str
    verified_version: str | None = None

    def __post_init__(self) -> None:
        if self.primary_lead is not None:
            public_url(self.primary_lead)


def _entry(product: str, name: str, site: str | None, question: str, *, lead: str | None = None,
           editions: tuple[str, ...] = ("Unspecified",), aliases: tuple[str, ...] = (), seed: bool = False) -> Coverage:
    return Coverage(
        Product(product, tuple(Label(value, "en") for value in (name, *aliases)),
                tuple(Edition(value.lower(), (Label(value, "en"),)) for value in editions), site),
        1 if seed else 2, CoverageState.SEED_PENDING if seed else CoverageState.QUEUED, lead or site, question,
    )


COVERAGE = (
    _entry("resolume", "Resolume", "https://resolume.com/", "Compare Arena and Avenue output routing in one release",
           lead="https://resolume.com/blog/27125", editions=("Arena", "Avenue"), seed=True),
    _entry("touchdesigner", "TouchDesigner", "https://derivative.ca/", "Pin build, operator, GPU and license tier",
           lead="https://derivative.ca/release", editions=("Non-Commercial", "Educational", "Commercial", "Pro"), seed=True),
    _entry("madmapper", "MadMapper", "https://madmapper.com/", "Verify mapper output, protocol and OS requirements",
           lead="https://madmapper.com/madmapper/software", seed=True),
    _entry("vdmx", "VDMX", "https://vidvox.net/", "Pin the edition, macOS build and texture-sharing path"),
    _entry("notch", "Notch", "https://www.notch.one/", "Separate Builder features from exported playback"),
    _entry("synesthesia", "Synesthesia", "https://synesthesia.live/", "Pin rendering requirements and scene formats"),
    _entry("modul8", "Modul8", "https://garagecube.com/modul8/", "Check archived builds and supported hardware"),
    _entry("heavym", "HeavyM", "https://www.heavym.net/", "Verify edition-specific outputs and remote control"),
    _entry("nestdrop", "NestDrop", "https://nestimmersion.ca/nestdrop.html", "Check release-specific capture and texture outputs"),
    _entry("obs", "OBS Studio", "https://obsproject.com/", "Separate built-in capture and encoding from plugins", aliases=("OBS",)),
    _entry("blender", "Blender", "https://www.blender.org/", "Pin render engine, GPU backend and export formats"),
    _entry("unreal", "Unreal Engine", "https://www.unrealengine.com/", "Track engine and plugin versions for live inputs",
           aliases=("Unreal",)),
    _entry("unity", "Unity", "https://unity.com/", "Separate editor release, render pipeline and package compatibility"),
    _entry("max", "Max/MSP", "https://cycling74.com/", "Track Max and Jitter versions, packages and platform support",
           aliases=("Max",), editions=("Max",)),
    _entry("processing", "Processing", "https://processing.org/", "Pin Java mode, rendering backend and library releases"),
    _entry("p5js", "p5.js", "https://p5js.org/", "Pin library, browser and renderer versions"),
    _entry("openframeworks", "openFrameworks", "https://openframeworks.cc/", "Check operating system, compiler and addons"),
    _entry("cinder", "Cinder", "https://libcinder.org/", "Track compiler, CinderBlocks and platform requirements"),
    _entry("hydra", "Hydra", "https://hydra.ojack.xyz/", "Separate web editor and hydra-synth release support"),
    _entry("glsl", "GLSL", "https://www.khronos.org/opengl/", "Pin shading language version and desktop versus ES profiles"),
    _entry("webgl", "WebGL", "https://www.khronos.org/webgl/", "Require browser and extension evidence for an exact API version"),
    _entry("webgpu", "WebGPU", "https://www.w3.org/TR/webgpu/", "Pin specification date and browser feature availability"),
    _entry("custom_tools", "Custom tools", None, "Require an owner, immutable revision and local test evidence"),
)
