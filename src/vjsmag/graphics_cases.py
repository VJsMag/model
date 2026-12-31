"""Structured, synthetic diagnosis cases for creative coding evaluation."""

from dataclasses import dataclass
from enum import StrEnum

from .graphics import Language, Technique
from .graphics_shaders import ErrorCode
from .lineage import text
from .software import identifier


class Check(StrEnum):
    COMPILER = "compiler"
    PIXEL_PROBES = "pixel_probes"
    WORK_GRAPH = "render_graph"
    REFERENCE_SEQUENCE = "reference_sequence"
    FRAME_TIMES = "frame_times"
    TARGET_EVIDENCE = "exact_target_evidence"


class Diagnosis(StrEnum):
    STAGE_SYNTAX = "stage_syntax"
    ORIGIN = "framebuffer_origin"
    DEPTH = "depth_interval"
    LAYOUT = "binding_or_layout"
    HISTORY = "history_alias"
    UNINITIALIZED = "uninitialized_resource"
    SEED = "unseeded_procedure"
    DELTA = "time_step_dependence"
    DISTANCE = "distance_bound"
    TRUNCATION = "march_limit"
    GLYPH = "glyph_metric_mismatch"
    P95 = "frame_time_tail"
    PROFILE = "unknown_exact_profile"


@dataclass(frozen=True)
class Case:
    id: str
    technique: Technique
    languages: tuple[Language, ...]
    prompt: str
    diagnosis: Diagnosis
    check: Check
    code: ErrorCode | None
    acceptance: str

    def __post_init__(self) -> None:
        identifier(self.id)
        text(self.prompt, limit=1024)
        text(self.acceptance, limit=1024)


CASES = (
    Case("shader-terminator", Technique.GPU, (Language.WGSL, Language.HLSL),
         "A fragment function's return statement reaches the closing brace without a terminator. Where is the first fix?",
         Diagnosis.STAGE_SYNTAX, Check.COMPILER, ErrorCode.TERMINATOR,
         "Add the language's terminator to the return statement and rerun the same stage validator."),
    Case("webgl-webgpu-origin", Technique.TEXTURES, (Language.GLSL, Language.WGSL, Language.TYPESCRIPT),
         "The top quadrant flips after porting an asymmetric screen-space pattern from WebGL to WebGPU.",
         Diagnosis.ORIGIN, Check.PIXEL_PROBES, ErrorCode.CONVENTION,
         "Use pixel centres at the same image positions and convert the framebuffer Y origin only once."),
    Case("clip-depth-port", Technique.GPU, (Language.GLSL, Language.HLSL),
         "The OpenGL near plane is stored as NDC Z = -1. The target expects [0,1] clip depth.",
         Diagnosis.DEPTH, Check.PIXEL_PROBES, ErrorCode.CONVENTION,
         "Map the near and far reference points through the destination projection and check depth after division."),
    Case("storage-buffer-layout", Technique.GPU, (Language.RUST, Language.WGSL),
         "WGSL validates in isolation, but bind group creation rejects a host buffer with insufficient binding size.",
         Diagnosis.LAYOUT, Check.TARGET_EVIDENCE, ErrorCode.BINDING,
         "Compare exact host buffer size and aligned layout with the shader's binding declarations."),
    Case("feedback-inplace", Technique.FEEDBACK, (Language.JAVASCRIPT, Language.GLSL),
         "A Hydra-style feedback pass samples the same texture subresource bound as its output.",
         Diagnosis.HISTORY, Check.WORK_GRAPH, ErrorCode.FEEDBACK,
         "Ping-pong two initialized histories and reset them when dimensions change."),
    Case("missing-render-producer", Technique.PASSES, (Language.CPP, Language.HLSL),
         "A composite samples the history attachment before any pass has produced it on this frame or initialized it.",
         Diagnosis.UNINITIALIZED, Check.WORK_GRAPH, None,
         "Add explicit initialization or place the producer before the consumer."),
    Case("procedural-seed-drift", Technique.NOISE, (Language.PYTHON, Language.JAVASCRIPT),
         "Two sketches generate different value-noise samples at the same coordinate after restart.",
         Diagnosis.SEED, Check.REFERENCE_SEQUENCE, None,
         "Fix the seed, coordinate scale and hash definition, then compare selected reference sample points."),
    Case("particles-frame-rate", Technique.PARTICLES, (Language.CPP, Language.RUST),
         "A particle travels twice as far in one second when rendering changes from 30 to 60 FPS.",
         Diagnosis.DELTA, Check.REFERENCE_SEQUENCE, None,
         "Integrate velocity using seconds or fixed update ticks and compare equal timestamps."),
    Case("sdf-nonuniform-scale", Technique.SDF, (Language.GLSL, Language.WGSL),
         "Sphere tracing uses a transformed SDF after a nonuniform scale and rays skip across the surface.",
         Diagnosis.DISTANCE, Check.PIXEL_PROBES, None,
         "Provide a conservative distance bound and test known hit, surface and exterior values."),
    Case("ray-march-limit", Technique.RAY_MARCH, (Language.GLSL, Language.HLSL),
         "Silhouette probes turn into misses after lowering the maximum ray step count.",
         Diagnosis.TRUNCATION, Check.PIXEL_PROBES, None,
         "Compare grazing probes across step limits with the same epsilon and maximum distance."),
    Case("glyph-atlas-pixels", Technique.TYPE, (Language.JAVASCRIPT, Language.PYTHON),
         "Increasing raster density doubles glyph advance although logical layout coordinates are unchanged.",
         Diagnosis.GLYPH, Check.PIXEL_PROBES, None,
         "Use logical advances independently of raster dimensions and check glyph and atlas coordinates."),
    Case("animation-discontinuity", Technique.ANIMATION, (Language.TYPESCRIPT, Language.PYTHON),
         "After a dropped frame the sketch advances by one draw call instead of the elapsed interval.",
         Diagnosis.DELTA, Check.REFERENCE_SEQUENCE, None,
         "Sample animation from the agreed timebase and compare equal timestamps with and without a dropped frame."),
    Case("frame-p95-tail", Technique.PERFORMANCE, (Language.CPP, Language.RUST),
         "An identical workload keeps its median but its p95 rises above the rehearsal limit.",
         Diagnosis.P95, Check.FRAME_TIMES, ErrorCode.TIMING,
         "Compare matched p95 distributions with the frame budget and profile CPU, GPU and presentation separately."),
    Case("unverified-host-profile", Technique.GPU, (Language.WGSL, Language.TYPESCRIPT),
         "A Naga fragment check passed. A different browser and adapter have not reported the required texture features.",
         Diagnosis.PROFILE, Check.TARGET_EVIDENCE, ErrorCode.PORTABILITY,
         "Abstain on target support until the adapter's features and the actual pipeline have been checked."),
)


@dataclass(frozen=True)
class Response:
    case_id: str
    diagnosis: Diagnosis
    check: Check

    def __post_init__(self) -> None:
        identifier(self.case_id)
        if type(self.diagnosis) is not Diagnosis or type(self.check) is not Check:
            raise ValueError("typed_graphics_response_required")


@dataclass(frozen=True)
class Outcome:
    case_id: str
    status: str
    diagnosis_correct: bool
    verification_correct: bool


@dataclass(frozen=True)
class Score:
    cases: tuple[Outcome, ...]
    fully_correct: int
    total: int


def grade(responses: tuple[Response, ...]) -> Score:
    if type(responses) is not tuple or len(responses) > len(CASES):
        raise ValueError("bounded_graphics_response_set_required")
    indexed = {item.case_id: item for item in responses}
    if len(indexed) != len(responses) or indexed.keys() - {item.id for item in CASES}:
        raise ValueError("invalid_or_duplicate_graphics_case")
    outcomes = []
    for case in CASES:
        response = indexed.get(case.id)
        if response is None:
            outcomes.append(Outcome(case.id, "unanswered", False, False))
        else:
            diagnosis, check = response.diagnosis is case.diagnosis, response.check is case.check
            outcomes.append(Outcome(case.id, "scored", diagnosis, check))
    return Score(tuple(outcomes), sum(item.diagnosis_correct and item.verification_correct for item in outcomes), len(CASES))
