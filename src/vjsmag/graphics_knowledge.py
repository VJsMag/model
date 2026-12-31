"""Creative coding knowledge and exact-scope source leads for private review."""

from dataclasses import dataclass
from datetime import date

from .decision_journal import DecisionJournal
from .evidence import stable_id
from .graphics import Language, Scope, Technique
from .software import Answer, Catalog, Facet, Question, ReleaseKey, identifier, public_url


@dataclass(frozen=True)
class LanguageGuide:
    language: Language
    role: str
    pin: str
    common_error: str


LANGUAGES = (
    LanguageGuide(Language.PYTHON, "Reference math, dataset generation and orchestration", "Python 3.12 and library wheels",
                  "Interpreter timing cannot predict shader or presentation time."),
    LanguageGuide(Language.RUST, "Native processing and GPU clients where profiling justifies them",
                  "Toolchain, Cargo.lock, wgpu release and backend", "A shader profile can outgrow the selected adapter."),
    LanguageGuide(Language.CPP, "Native openFrameworks, engine extensions and graphics API integration",
                  "Compiler, C++ standard, target ABI and SDK", "An addon built for a different ABI can fail to link."),
    LanguageGuide(Language.GLSL, "Shader stages for OpenGL, WebGL or Vulkan",
                  "Exact desktop or ES language version, API, stage and profile",
                  "Desktop GLSL declarations and explicit binding rules do not automatically apply to WebGL."),
    LanguageGuide(Language.HLSL, "Direct3D shading and code translated by engines",
                  "Compiler, entry point, shader model, engine pipeline and target backend",
                  "Vulkan translation does not establish a DXIL or engine material result."),
    LanguageGuide(Language.WGSL, "WebGPU and supported wgpu shader stages",
                  "Language revision or validator, adapter features and limits",
                  "Valid WGSL can still fail bind group, pipeline or device validation."),
    LanguageGuide(Language.JAVASCRIPT, "Browser sketches, p5.js, Hydra and GPU orchestration",
                  "Browser build, library release, renderer and extensions",
                  "A requestAnimationFrame delta measures cadence, including waits and scheduling."),
    LanguageGuide(Language.TYPESCRIPT, "Typed browser and application orchestration",
                  "Compiler, tsconfig, DOM/WebGPU declarations and runtime browser",
                  "Successful type checking establishes no runtime GPU support."),
)


@dataclass(frozen=True)
class Target:
    release: ReleaseKey
    languages: tuple[Language, ...]
    backend_scope: str
    primary_lead: str
    review_task: str

    def __post_init__(self) -> None:
        public_url(self.primary_lead)


# Target labels select a manual or test queue. No installed backend or supported feature is implied.
TARGETS = (
    Target(ReleaseKey("processing", "unspecified", "4.3"), (Language.JAVA, Language.GLSL), "P2D/P3D and bundled runtime",
           "https://processing.org/reference/", "Compare Java mode shader conventions and pixel density on a pinned renderer."),
    Target(ReleaseKey("p5js", "unspecified", "1.11.3"), (Language.JAVASCRIPT, Language.GLSL), "P2D or WEBGL and exact browser",
           "https://p5js.org/reference/p5/createShader/", "Check GLSL ES profile, precision and texture origin in the selected renderer."),
    Target(ReleaseKey("openframeworks", "unspecified", "0.12.0"), (Language.CPP, Language.GLSL), "Programmable GL renderer and ABI",
           "https://openframeworks.cc/documentation/gl/ofShader/", "Pin compiler, addons and texture target before porting a shader."),
    Target(ReleaseKey("hydra", "unspecified", "1.3.29"), (Language.JAVASCRIPT, Language.GLSL), "hydra-synth package and browser build",
           "https://github.com/hydra-synth/hydra-synth", "Test source and output-buffer ownership and history reset."),
    Target(ReleaseKey("touchdesigner", "commercial", "2023.12000"), (Language.PYTHON, Language.GLSL, Language.GRAPH),
           "Exact installed build, GPU backend and GLSL TOP mode", "https://docs.derivative.ca/GLSL_TOP",
           "Resolve the exact build and verify texture input uniforms and cook timing."),
    Target(ReleaseKey("webgl", "unspecified", "2.0"), (Language.JAVASCRIPT, Language.TYPESCRIPT, Language.GLSL),
           "WebGL 2 specification and exact browser", "https://registry.khronos.org/webgl/specs/latest/2.0/",
           "Query extensions, fragment limits and renderable versus filterable texture formats."),
    Target(ReleaseKey("webgpu", "unspecified", "1.0"), (Language.JAVASCRIPT, Language.TYPESCRIPT, Language.WGSL, Language.RUST),
           "API specification and exact browser or wgpu implementation", "https://www.w3.org/TR/webgpu/",
           "Pin the spec snapshot, backend, device limits and shader-visible layout."),
    Target(ReleaseKey("unreal", "unspecified", "5.4.4"), (Language.CPP, Language.HLSL, Language.GRAPH),
           "RHI, material domain, feature level and plugin build",
           "https://dev.epicgames.com/documentation/en-us/unreal-engine/unreal-engine-5-4-documentation",
           "Check material pass availability, temporal history and the actual RHI frame profiler."),
    Target(ReleaseKey("unity", "unspecified", "6000.0.23f1"), (Language.CSHARP, Language.HLSL, Language.GRAPH),
           "Editor release, render pipeline package and graphics API", "https://docs.unity3d.com/6000.0/Documentation/Manual/",
           "Identify URP, HDRP or built-in pipeline before changing pass order or shader includes."),
    Target(ReleaseKey("notch", "builder", "1.0"), (Language.GRAPH,), "Builder and exact exported playback host",
           "https://manual.notch.one/", "Resolve the exact Builder build, node capability and export runtime independently."),
    Target(ReleaseKey("glsl", "vulkan", "4.50"), (Language.GLSL,), "Vulkan shader environment",
           "https://registry.khronos.org/OpenGL/specs/gl/GLSLangSpec.4.50.pdf",
           "Check version, resource layout, stage and viewport convention."),
    Target(ReleaseKey("glsl", "es", "3.00"), (Language.GLSL,), "WebGL 2 shader environment",
           "https://registry.khronos.org/OpenGL/specs/es/3.0/GLSL_ES_Specification_3.00.pdf",
           "Verify ES precision and stage interfaces under the actual browser and linker."),
    Target(ReleaseKey("hlsl", "direct3d", "6.0"), (Language.HLSL,), "Direct3D shader model and DXC",
           "https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/dx-graphics-hlsl",
           "Pin the stage and compiler profile, verify semantics and validate DXIL separately."),
    Target(ReleaseKey("wgsl", "webgpu", "1.0"), (Language.WGSL,), "Pinned WGSL snapshot and WebGPU implementation",
           "https://www.w3.org/TR/WGSL/", "Validate the grammar and bind group layouts, then test on the actual device."),
)


@dataclass(frozen=True)
class Principle:
    technique: Technique
    method: str
    diagnostic: str
    cost: str


PRINCIPLES = (
    Principle(Technique.PARTICLES, "Integrate at fixed dt and separate simulation from drawing.",
              "Inspect spawn rate, lifetime, update ordering and depth blending separately.", "Updates scale with live count."),
    Principle(Technique.NOISE, "Separate seed, lattice scale and octave count.",
              "Check continuity and sampling near the highest retained frequency.", "Each octave adds samples."),
    Principle(Technique.FEEDBACK, "Read previous history and write a distinct target, then swap.",
              "Initialize both buffers and reset history on resize or discontinuities.", "Two histories cost allocation and bandwidth."),
    Principle(Technique.RAY_MARCH, "Cap steps and distance with a positive hit epsilon.",
              "Test a known hit, a miss and grazing silhouettes.", "Worst case scales with pixels times step bound."),
    Principle(Technique.SDF, "Use a signed distance with an explicit negative-inside convention.",
              "Check centre, surface and exterior values under transforms.", "Nonuniform transforms require a conservative distance bound."),
    Principle(Technique.TEXTURES, "Build in linear light and treat texture, render-target and display encodings separately.",
              "Check derivatives, tiling and format capabilities on the target.", "Octaves, samples and mip levels affect throughput."),
    Principle(Technique.TYPE, "Preserve placement, legibility and spacing before animation.",
              "Distinguish logical glyph layout from raster resolution and atlas coordinates.", "Glyph coverage and overdraw affect blending work."),
    Principle(Technique.ANIMATION, "Drive motion from a defined timebase and interpolation curve.",
              "Compare the same timestamp at different update rates and after a discontinuity.", "Simulation cadence differs from presentation cadence."),
    Principle(Technique.GPU, "Check shader stage interfaces, bindings, buffer layout and enabled device features.",
              "Distinguish compiler validation from pipeline creation and backend output.", "Features, alignments and limits are device-scoped."),
    Principle(Technique.PASSES, "Give each pass an explicit read/write set and resource format.",
              "Trace first writers, hazards, resolves and history ownership.", "Lifetime and attachment bytes inform a memory estimate."),
    Principle(Technique.PERFORMANCE, "Warm the workload and report CPU, GPU and presentation times separately.",
              "Compare distributions on the same adapter, timing basis and workload.", "High p95 can hide behind acceptable average frame time."),
)


def scoped_question(scope: Scope, topic: str) -> Question:
    """Bind the existing catalogue question to backend and shader profile as well as environment."""
    identifier(topic)
    digest = stable_id(scope.backend, scope.shader_profile, topic)
    return Question(scope.release, scope.environment, Facet.WORKFLOW, "graphics_" + digest)


def evidence_answer(catalog: Catalog, scope: Scope, topic: str, *, on: date,
                    journal: DecisionJournal | None = None) -> Answer:
    return catalog.answer(scoped_question(scope, topic), on=on, journal=journal)
