"""Reproducible graphics references, diagnostics, portability and scope checks."""

from dataclasses import replace
from datetime import date
from fractions import Fraction
from importlib.util import find_spec
import os
from pathlib import Path
import tempfile
import unittest

from vjsmag.graphics import (
    VULKAN_POSITIVE_VIEWPORT, WEBGL, WEBGPU, Capabilities, Extent, Feature, Format, Language,
    PassKind, RenderGraph, RenderPass, Requirement, Scope, Technique, Texture, frame_budget_ms, portability,
)
from vjsmag.graphics_cases import CASES, Check, Diagnosis, Response, grade
from vjsmag.graphics_cli import references
from vjsmag.graphics_knowledge import LANGUAGES, PRINCIPLES, TARGETS, evidence_answer, scoped_question
from vjsmag.graphics_reference import (
    FrameTimes, Scene, TimingScope, Workload, compare_frames, graph_for, run_reference, sphere_distance,
)
from vjsmag.graphics_shaders import (
    SHADERS, ErrorCode, FixtureId, compile_glslang, explain_compiler, inspect_shader, validate_naga,
)
from vjsmag.software import Basis, Catalog, Deployment, Edition, Environment, Fact, Label, Product, Release, ReleaseKey


def scope():
    return Scope(ReleaseKey("synthetic_web", "reference", "2.0"), Environment(
        "SyntheticOS", "1.1", "x86_64", Deployment.BROWSER, "Synthetic browser", "5.0",
    ), "webgpu", "wgsl-reference")


class GraphicsContractTests(unittest.TestCase):
    def test_pixel_centres_origin_and_perspective_division(self):
        raster = Extent(16, 8)
        self.assertEqual(WEBGL.fragment_centre(0, 0, raster), (Fraction(1, 2), Fraction(15, 2)))
        self.assertEqual(WEBGPU.fragment_centre(0, 0, raster), (Fraction(1, 2), Fraction(1, 2)))
        for convention in (WEBGL, WEBGPU, VULKAN_POSITIVE_VIEWPORT):
            self.assertEqual(convention.image_uv(0, 0, raster), (Fraction(1, 32), Fraction(1, 16)))
            self.assertEqual(convention.image_uv(15, 7, raster), (Fraction(31, 32), Fraction(15, 16)))
        self.assertEqual(WEBGPU.image_ndc(0, 0, raster), (Fraction(-15, 16), Fraction(7, 8)))
        self.assertEqual(VULKAN_POSITIVE_VIEWPORT.image_ndc(0, 0, raster), (Fraction(-15, 16), Fraction(-7, 8)))
        self.assertEqual(WEBGL.window_depth(-2, 2), 0)
        self.assertEqual(WEBGL.window_depth(0, 2), Fraction(1, 2))
        self.assertEqual(WEBGL.window_depth(2, 2), 1)
        self.assertEqual(WEBGPU.window_depth(0, 2), 0)
        self.assertEqual(WEBGPU.window_depth(1, 2), Fraction(1, 2))
        self.assertEqual(WEBGPU.window_depth(2, 2), 1)
        with self.assertRaisesRegex(ValueError, "positive_clip_w_required"):
            WEBGPU.window_depth(0, 0)

    def test_checker_shader_conventions_have_same_asymmetric_reference(self):
        raster = Extent(16, 16)
        art = run_reference(Workload(Scene.CHECKER, raster, 1, 314))
        self.assertEqual(art.final_pixels.count(255), 64)
        for x, y, expected in ((0, 0, 255), (7, 7, 255), (8, 0, 0), (0, 8, 0), (15, 15, 0)):
            with self.subTest(x=x, y=y):
                px, py = WEBGL.fragment_centre(x, y, raster)
                es_white = px < 8 and 16 - py < 8
                px, py = WEBGPU.fragment_centre(x, y, raster)
                top_left_white = px < 8 and py < 8
                self.assertEqual(art.pixel(x, y), expected)
                self.assertEqual(es_white, bool(expected))
                self.assertEqual(top_left_white, bool(expected))

    def test_passes_reject_inplace_feedback_and_missing_writers(self):
        raster = Extent(16, 16)
        history = Texture("prev", raster, Format.R8)
        final = Texture("final", raster, Format.RGBA16F)
        with self.assertRaisesRegex(ValueError, "render_pass_read_before_write"):
            RenderGraph((history, final), (RenderPass("bad", PassKind.DRAW, ("prev",), ("final",)),)).validate()
        with self.assertRaisesRegex(ValueError, "render_pass_read_write_alias"):
            RenderGraph((replace(history, initialized=True),), (RenderPass(
                "alias", PassKind.DRAW, ("prev",), ("prev",)),)).validate()
        a, b = graph_for(Scene.FEEDBACK, raster), graph_for(Scene.FEEDBACK, raster, odd=True)
        self.assertEqual(a.validate(), 768)
        self.assertEqual(a.passes[0].writes, b.passes[0].reads)
        self.assertEqual(a.passes[0].reads, b.passes[0].writes)
        self.assertEqual(graph_for(Scene.PASSES, raster).validate(), 512)

    def test_portability_checks_exact_revision_feature_and_limits(self):
        context = scope()
        needs = Requirement(frozenset({Feature.FLOAT_ATTACHMENT, Feature.FLOAT_FILTER}), Extent(2048, 1024))
        adapter = Capabilities(context, frozenset({Feature.FLOAT_ATTACHMENT}), frozenset(), 4096, "synthetic adapter fixture")
        self.assertEqual(portability(context, needs, adapter).status, "unknown")
        unavailable = replace(adapter, unavailable=frozenset({Feature.FLOAT_FILTER}), max_texture_2d=1024)
        denied = portability(context, needs, unavailable)
        self.assertEqual(denied.status, "incompatible_with_reported_limits")
        self.assertEqual(denied.reasons, ("float_texture_filtering", "texture_extent_exceeds_adapter_limit"))
        compatible = replace(adapter, available=needs.required)
        self.assertEqual(portability(context, needs, compatible).status, "eligible_for_backend_validation")
        later = replace(context, release=replace(context.release, version="2.1"))
        self.assertEqual(portability(later, needs, compatible).status, "unknown")
        self.assertEqual(portability(replace(context, shader_profile="wgsl-other"), needs, compatible).status, "unknown")

    def test_versioned_source_leads_and_catalogue_never_transfer_between_backends(self):
        self.assertEqual({row.language for row in LANGUAGES},
                         {Language.PYTHON, Language.RUST, Language.CPP, Language.GLSL, Language.HLSL,
                          Language.WGSL, Language.JAVASCRIPT, Language.TYPESCRIPT})
        self.assertEqual({row.technique for row in PRINCIPLES}, set(Technique))
        self.assertTrue({"processing", "p5js", "openframeworks", "hydra", "touchdesigner", "webgl", "webgpu",
                         "unreal", "unity", "notch", "wgsl", "hlsl", "glsl"} <= {row.release.product for row in TARGETS})
        exact = scope()
        item = Product("synthetic_web", (Label("Synthetic Web", "en"),),
                       (Edition("reference", (Label("Reference", "en"),)),), None)
        question = scoped_question(exact, "passes")
        observed = Fact("synthetic_pass", question, Basis.TESTED, True, "Synthetic workflow.",
                        date(2026, 8, 1), date(2027, 1, 1))
        catalog = Catalog((item,), (Release(exact.release, None),), (observed,))
        when = date(2026, 12, 1)
        self.assertEqual(evidence_answer(catalog, exact, "passes", on=when).reason, "review_journal_required")
        changed = replace(exact, backend="another-api")
        self.assertEqual(evidence_answer(catalog, changed, "passes", on=when).reason,
                         "exact_environment_or_topic_unrecorded")


class ReferenceAndEvaluationTests(unittest.TestCase):
    def test_reference_sdf_ray_hits_and_work_bounds(self):
        self.assertEqual(sphere_distance(0, 0, 0), -.55)
        self.assertEqual(sphere_distance(.55, 0, 0), 0)
        self.assertAlmostEqual(sphere_distance(1, 0, 0), .45)
        config = Workload(Scene.RAY_MARCH, Extent(16, 16), 5, 314)
        report = run_reference(config)
        self.assertEqual(report.pixel(0, 0), 0)
        self.assertEqual(report.pixel(8, 8), 253)
        self.assertEqual(report.work[0].distance_evaluations, 1932)
        self.assertLessEqual(max(item.distance_evaluations for item in report.work), 16 * 16 * config.ray_steps)
        self.assertTrue(all(pixel == 0 for pixel in run_reference(replace(config, ray_steps=1)).final_pixels))
        with self.assertRaisesRegex(ValueError, "bounded_synthetic_workload_required"):
            replace(config, extent=Extent(512, 512))
        with self.assertRaisesRegex(ValueError, "bounded_synthetic_workload_required"):
            replace(config, scene="arbitrary user program")

    def test_feedback_decay_particles_noise_typography_and_steps(self):
        config = Workload(Scene.FEEDBACK, Extent(16, 16), 4, 314)
        feedback = run_reference(config)
        self.assertEqual(tuple(feedback.pixel(x, 8) for x in range(5)), (107, 143, 191, 255, 0))
        particles = run_reference(replace(config, scene=Scene.PARTICLES))
        self.assertEqual([item.particle_updates for item in particles.work], [16] * 4)
        self.assertNotEqual(particles.frame_sha256[0], particles.frame_sha256[-1])
        noise = run_reference(replace(config, scene=Scene.NOISE))
        self.assertEqual(noise.work[0].noise_lattice_corners, 2048)
        self.assertEqual(noise.pixel(0, 0), 153)
        self.assertNotEqual(run_reference(replace(config, scene=Scene.NOISE, seed=315)).frame_sha256, noise.frame_sha256)
        letters = run_reference(replace(config, scene=Scene.TYPE))
        self.assertEqual(letters.final_pixels.count(255), 11)
        self.assertNotEqual(letters.frame_sha256[0], letters.frame_sha256[-1])
        animation = run_reference(replace(config, scene=Scene.ANIMATION))
        self.assertEqual((animation.pixel(0, 8), animation.pixel(6, 8), animation.pixel(7, 9)), (0, 255, 255))
        composite = run_reference(replace(config, scene=Scene.PASSES))
        self.assertEqual((composite.pixel(0, 0), composite.pixel(15, 0), composite.work[0].pixel_writes), (255, 0, 512))
        self.assertEqual(references(), references())

    def test_regression_uses_p95_and_equal_timing_scope(self):
        specimen = Workload(Scene.RAY_MARCH, Extent(16, 16), 4, 314)
        context = TimingScope(specimen, "synthetic_cpu_ns", "reference123", "test-machine", 1)
        normal = FrameTimes(context, (10_000_000,) * 20)
        slower = FrameTimes(context, (10_000_000,) * 18 + (19_000_000, 20_000_000))
        self.assertEqual(normal.percentile_ns(Fraction(1, 2)), slower.percentile_ns(Fraction(1, 2)))
        comparison = compare_frames(normal, slower, rate_hz=60)
        self.assertEqual(comparison.status, "p95_regressed")
        self.assertEqual(comparison.relative_change, Fraction(9, 10))
        self.assertTrue(comparison.budget_exceeded)
        self.assertEqual(frame_budget_ms(60), Fraction(50, 3))
        changed = replace(slower, scope=replace(context, machine="another-machine"))
        self.assertEqual(compare_frames(normal, changed, rate_hz=60).status, "incomparable")
        self.assertEqual(compare_frames(normal, normal, rate_hz=60).status, "within_p95_regression_tolerance")

    def test_evaluation_scores_check_separately_and_no_raw_source(self):
        self.assertEqual({item.technique for item in CASES}, set(Technique))
        answers = tuple(Response(item.id, item.diagnosis, item.check) for item in CASES)
        self.assertEqual(grade(answers).fully_correct, 14)
        answer = Response("shader-terminator", Diagnosis.STAGE_SYNTAX, Check.WORK_GRAPH)
        result = grade((answer,))
        self.assertTrue(result.cases[0].diagnosis_correct)
        self.assertFalse(result.cases[0].verification_correct)
        self.assertEqual(result.cases[1].status, "unanswered")
        with self.assertRaisesRegex(ValueError, "invalid_or_duplicate_graphics_case"):
            grade((answer, answer))


class ShaderTests(unittest.TestCase):
    def test_inert_lexical_diagnostics_and_bounded_input(self):
        for case in SHADERS:
            with self.subTest(profile=case.profile):
                self.assertEqual(inspect_shader(case.source, case.language), ())
                self.assertIs(inspect_shader(case.broken, case.language)[0].code, ErrorCode.TERMINATOR)
        self.assertEqual(inspect_shader("/* nested /* allowed */ here */", Language.WGSL), ())
        self.assertIs(inspect_shader("/* comment", Language.WGSL)[0].code, ErrorCode.OPEN_COMMENT)
        self.assertIs(inspect_shader("f(]", Language.HLSL)[0].code, ErrorCode.DELIMITER)
        self.assertIs(inspect_shader("#include <host.txt>", Language.GLSL)[0].code, ErrorCode.DIRECTIVE)
        self.assertIs(inspect_shader("ÿ" * 10_000, Language.GLSL)[0].code, ErrorCode.SOURCE_LIMIT)
        dialogue = explain_compiler("ERROR: /private/test.frag:12: 'xx' : undeclared identifier")
        self.assertEqual((dialogue.code, dialogue.line), (ErrorCode.UNDECLARED, 12))
        self.assertNotIn("/private", repr(dialogue))

    def test_unknown_native_tool_is_not_launched(self):
        self.assertEqual(compile_glslang(FixtureId.GLSL_ES, None).status, "not_run_validator_missing")
        self.assertEqual(validate_naga(None).status, "not_run_validator_missing")
        with tempfile.TemporaryDirectory() as root:
            marker = Path(root) / "executed"
            program = Path(root) / "glslangValidator"
            program.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
            program.chmod(0o700)
            result = compile_glslang(FixtureId.GLSL_ES, program)
            self.assertEqual(result.status, "not_run_validator_digest_mismatch")
            self.assertFalse(marker.exists())
        with self.assertRaisesRegex(ValueError, "known_glslang_fixture_required"):
            compile_glslang(FixtureId.WGSL, None)

    @unittest.skipUnless(os.environ.get("VJSMAG_GLSLANG"), "pinned native compiler not supplied")
    def test_actual_glsl_and_hlsl_fixture_validation(self):
        for key in (FixtureId.GLSL_VULKAN, FixtureId.GLSL_ES, FixtureId.HLSL):
            with self.subTest(shader=key):
                result = compile_glslang(key, Path(os.environ["VJSMAG_GLSLANG"]))
                self.assertEqual(result.status, "fixture_pair_passed")
                self.assertTrue(result.valid_fixture_accepted)
                self.assertTrue(result.negative_fixture_rejected)
                if key is not FixtureId.GLSL_ES:
                    self.assertRegex(result.spirv_sha256, r"^[a-f0-9]{64}$")

    @unittest.skipUnless(os.environ.get("VJSMAG_NAGA_WASM") and find_spec("wasmtime"), "pinned Naga WASI not supplied")
    def test_actual_wgsl_fixture_validation_in_sandbox(self):
        binary = Path(os.environ["VJSMAG_NAGA_WASM"])
        result = validate_naga(binary)
        self.assertEqual(result.status, "fixture_pair_passed")
        self.assertTrue(result.valid_fixture_accepted)
        self.assertTrue(result.negative_fixture_rejected)
        self.assertIs(result.diagnostic.code, ErrorCode.TERMINATOR)
        with tempfile.TemporaryDirectory() as root:
            other = Path(root) / "unpinned.wasm"
            other.write_bytes(b"\x00asm")
            self.assertEqual(validate_naga(other).status, "not_run_validator_digest_mismatch")
