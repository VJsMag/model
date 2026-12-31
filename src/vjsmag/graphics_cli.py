"""Offline knowledge, bounded references, shader checks and creative coding evaluation."""

import argparse
from dataclasses import asdict
from enum import StrEnum
from fractions import Fraction
import json
from pathlib import Path
import sys

from .graphics import Extent, Language, frame_budget_ms
from .graphics_cases import CASES, Check, Diagnosis, Response, grade
from .graphics_knowledge import LANGUAGES, PRINCIPLES, TARGETS
from .graphics_reference import Scene, Workload, graph_for, measure_reference, run_reference
from .graphics_shaders import (
    MAX_SOURCE, SHADERS, ErrorCode, FixtureId, compile_glslang, explain, inspect_shader, validate_naga,
)


def _encode(value: object) -> object:
    if isinstance(value, Fraction):
        return {"numerator": value.numerator, "denominator": value.denominator}
    raise TypeError("unsupported_graphics_json_value")


class Artifact(StrEnum):
    KNOWLEDGE = "knowledge"
    CASES = "cases"
    ANSWERS = "answer-key"
    GRADE = "grade"
    REFERENCE = "reference"
    CHECK_SHADERS = "check-shaders"
    DIAGNOSE = "diagnose"
    INSPECT_SHADER = "inspect-shader"
    BENCHMARK = "benchmark"


def references() -> tuple[dict[str, object], ...]:
    reports = []
    for scene in Scene:
        spec = Workload(scene, Extent(16, 16), 5, 314)
        report = run_reference(spec)
        reports.append({
            "scene": scene,
            "extent": asdict(spec.extent),
            "frame_sha256": report.frame_sha256,
            "work": tuple(asdict(item) for item in report.work),
            "nominal_graph_bytes": graph_for(scene, spec.extent).validate(),
            "top_left": report.pixel(0, 0),
            "centre": report.pixel(8, 8),
            "nonzero_final_pixels": sum(value != 0 for value in report.final_pixels),
            "status": report.status,
        })
    return tuple(reports)


def _grade_stdin() -> object:
    raw = sys.stdin.buffer.read(MAX_SOURCE + 1)
    if len(raw) > MAX_SOURCE:
        raise ValueError("graphics_answer_limit")
    records = json.loads(raw)
    if type(records) is not list or len(records) > len(CASES):
        raise ValueError("expected_graphics_case_rows")
    responses = []
    for row in records:
        if type(row) is not list or len(row) != 3 or any(type(value) is not str for value in row):
            raise ValueError("expected_case_diagnosis_check_triplet")
        responses.append(Response(row[0], Diagnosis(row[1]), Check(row[2])))
    return asdict(grade(tuple(responses)))


def _inspect_stdin(language: Language) -> object:
    raw = sys.stdin.buffer.read(MAX_SOURCE + 1)
    if len(raw) > MAX_SOURCE:
        return [asdict(explain(ErrorCode.SOURCE_LIMIT))]
    try:
        source = raw.decode("utf-8")
    except UnicodeError:
        return [asdict(explain(ErrorCode.TOKEN))]
    return [asdict(item) for item in inspect_shader(source, language)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for artifact in (Artifact.KNOWLEDGE, Artifact.CASES, Artifact.ANSWERS, Artifact.GRADE, Artifact.REFERENCE):
        commands.add_parser(artifact)
    shaders = commands.add_parser(Artifact.CHECK_SHADERS)
    shaders.add_argument("--glslang", type=Path)
    shaders.add_argument("--naga-wasm", type=Path)
    shaders.add_argument("--require-compiled", action="store_true")
    diagnosis = commands.add_parser(Artifact.DIAGNOSE)
    diagnosis.add_argument("code", type=ErrorCode, choices=tuple(ErrorCode))
    inspect = commands.add_parser(Artifact.INSPECT_SHADER)
    inspect.add_argument("language", type=Language, choices=(Language.GLSL, Language.WGSL, Language.HLSL))
    benchmark = commands.add_parser(Artifact.BENCHMARK)
    benchmark.add_argument("scene", type=Scene, choices=tuple(Scene))
    benchmark.add_argument("--frames", type=int, default=16)
    benchmark.add_argument("--size", type=int, default=32)
    benchmark.add_argument("--hz", type=Fraction, default=Fraction(60))
    benchmark.add_argument("--machine", required=True, help="Local label for the machine profile.")
    args = parser.parse_args(argv)
    artifact = Artifact(args.command)
    result: object
    status = 0
    try:
        match artifact:
            case Artifact.KNOWLEDGE:
                result = {"languages": tuple(map(asdict, LANGUAGES)), "principles": tuple(map(asdict, PRINCIPLES)),
                          "unverified_versioned_source_leads": tuple(map(asdict, TARGETS))}
            case Artifact.CASES:
                result = [{"id": item.id, "technique": item.technique, "languages": item.languages,
                           "prompt": item.prompt} for item in CASES]
            case Artifact.ANSWERS:
                result = [asdict(item) for item in CASES]
            case Artifact.GRADE:
                result = _grade_stdin()
            case Artifact.REFERENCE:
                result = references()
            case Artifact.DIAGNOSE:
                result = asdict(explain(args.code))
            case Artifact.INSPECT_SHADER:
                result = _inspect_stdin(args.language)
            case Artifact.CHECK_SHADERS:
                cases = []
                for item in SHADERS:
                    compiler = (validate_naga(args.naga_wasm) if item.id is FixtureId.WGSL
                                else compile_glslang(item.id, args.glslang))
                    cases.append({"id": item.id, "expectation": item.expectation,
                                  "lexical_positive": tuple(map(asdict, inspect_shader(item.source, item.language))),
                                  "lexical_negative": tuple(map(asdict, inspect_shader(item.broken, item.language))),
                                  "compiler": asdict(compiler)})
                    if args.require_compiled and compiler.status != "fixture_pair_passed":
                        status = 1
                result = cases
            case Artifact.BENCHMARK:
                work = Workload(args.scene, Extent(args.size, args.size), args.frames, 314)
                timings = measure_reference(work, machine=args.machine)
                p95 = timings.percentile_ns(Fraction(95, 100))
                budget = frame_budget_ms(args.hz) * 1_000_000
                result = {"status": "local_cpu_kernel_wall_clock", "timing_scope": asdict(timings.scope),
                          "p50_ns": timings.percentile_ns(Fraction(1, 2)), "p95_ns": p95,
                          "frame_budget_ns": budget, "p95_exceeds_budget": p95 > budget,
                          "samples_ns": timings.samples_ns}
    except (ValueError, RecursionError):
        print(json.dumps({"error": "invalid_graphics_input"}), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, default=_encode, allow_nan=False, ensure_ascii=False))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
