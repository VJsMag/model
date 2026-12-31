"""Inert shader diagnostics and optional validation of reviewed synthetic fixtures."""

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from importlib import import_module, metadata
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .graphics import Language

MAX_SOURCE = 16_384
NAGA_SHA256 = "8728b3a7c3b94f3860fd03f5722b3bba3857379e6dce4eed181592e0b9c7996a"
GLSLANG_SHA256 = "3a4fb1feabbe3f2a61a42f067d67c0d2ee6a982ea863fb02c66b7aa271f830eb"


class ErrorCode(StrEnum):
    SOURCE_LIMIT = "source_limit"
    OPEN_COMMENT = "open_comment"
    DELIMITER = "delimiter_mismatch"
    TERMINATOR = "missing_statement_terminator"
    DIRECTIVE = "directive_outside_fixture_subset"
    TOKEN = "unexpected_token"
    TYPE = "type_or_interface_mismatch"
    UNDECLARED = "undeclared_symbol"
    COMPILER = "compiler_rejected"
    BINDING = "binding_or_layout_mismatch"
    CONVENTION = "coordinate_convention_mismatch"
    FEEDBACK = "feedback_resource_alias"
    TIMING = "frame_time_regression"
    PORTABILITY = "exact_target_unverified"


_EXPLANATIONS = {
    ErrorCode.SOURCE_LIMIT: ("The source exceeds the bounded diagnostic window.",
                             "Extract the smallest shader stage that reproduces the issue."),
    ErrorCode.OPEN_COMMENT: ("A block comment is unfinished.", "Close the block comment before checking later diagnostics."),
    ErrorCode.DELIMITER: ("A bracket, brace or parenthesis is unmatched.", "Fix the first delimiter error and recheck."),
    ErrorCode.TERMINATOR: ("The statement appears to reach a closing brace without a terminator.",
                           "Check the reported statement and the line immediately before the compiler cursor."),
    ErrorCode.DIRECTIVE: ("This local shader fixture subset allows the GLSL version directive only.",
                          "Inspect a self-contained shader with declared version and stage."),
    ErrorCode.TOKEN: ("The shader includes a token outside the checked subset or the compiler found a syntax error.",
                      "Compare the token with the syntax of the exact source language and stage."),
    ErrorCode.TYPE: ("The compiler could not match the types or interfaces at this stage.",
                     "Check vector width, scalar type, constructor, input locations and target profile."),
    ErrorCode.UNDECLARED: ("The symbol is missing from this scope.",
                           "Check its binding or declaration and whether the selected language profile provides it."),
    ErrorCode.COMPILER: ("The selected shader compiler rejected the stage.",
                         "Inspect its first diagnostic using the same profile and entry point."),
    ErrorCode.BINDING: ("The shader and host resource declarations disagree.",
                        "Compare group, binding, sample type, access and buffer alignment."),
    ErrorCode.CONVENTION: ("Coordinate origins or clip-space transforms differ between source and destination.",
                           "Compare pixel-centre probes and the depth interval, then convert at one boundary."),
    ErrorCode.FEEDBACK: ("A pass reads the resource it is writing.",
                         "Use a previous and current target, initialize both, then swap only after the pass."),
    ErrorCode.TIMING: ("The frame-time tail grew for the stated workload.",
                       "Compare p95 with an identical timing basis, adapter, workload and warmup."),
    ErrorCode.PORTABILITY: ("Support on the exact host and graphics backend is unknown.",
                            "Pin the release, profile and device limits, then validate pipeline creation locally."),
}


@dataclass(frozen=True)
class Diagnostic:
    code: ErrorCode
    line: int | None
    cause: str
    next_check: str


def explain(code: ErrorCode, line: int | None = None) -> Diagnostic:
    cause, repair = _EXPLANATIONS[code]
    return Diagnostic(code, line, cause, repair)


def inspect_shader(source: str, language: Language) -> tuple[Diagnostic, ...]:
    """Bounded lexical checks. Source text stays data and this is not a full compiler."""
    if type(source) is not str or type(language) is not Language or language not in (Language.GLSL, Language.WGSL, Language.HLSL):
        raise ValueError("supported_shader_text_required")
    if len(source) > MAX_SOURCE:
        return (explain(ErrorCode.SOURCE_LIMIT),)
    try:
        if len(source.encode("utf-8")) > MAX_SOURCE:
            return (explain(ErrorCode.SOURCE_LIMIT),)
    except UnicodeError:
        return (explain(ErrorCode.TOKEN),)
    diagnostics: list[Diagnostic] = []
    stack: list[tuple[str, int]] = []
    comment_depth, comment_line = 0, 0
    line, index = 1, 0
    returns: dict[int, int] = {}
    punct = {")": "(", "]": "[", "}": "{"}
    while index < len(source) and len(diagnostics) < 16:
        pair = source[index:index + 2]
        char = source[index]
        if char == "\n":
            line += 1
        if comment_depth:
            if pair == "*/":
                comment_depth -= 1
                index += 2
                continue
            if pair == "/*" and language is Language.WGSL:
                comment_depth += 1
                index += 2
                continue
        elif pair == "/*":
            comment_depth, comment_line = 1, line
            index += 2
            continue
        elif pair == "//" or char == "#":
            end = source.find("\n", index)
            end = len(source) if end < 0 else end
            if char == "#" and (language is not Language.GLSL or not re.fullmatch(
                r"#version[ \t]+[0-9]{3}(?:[ \t]+(?:es|core|compatibility))?[ \t\r]*", source[index:end],
            )):
                diagnostics.append(explain(ErrorCode.DIRECTIVE, line))
            index = end
            continue
        elif char in "([{":
            stack.append((char, line))
        elif char in punct:
            if not stack or stack[-1][0] != punct[char]:
                diagnostics.append(explain(ErrorCode.DELIMITER, line))
            else:
                pending = returns.pop(len(stack), None)
                if char == "}" and pending is not None:
                    diagnostics.append(explain(ErrorCode.TERMINATOR, pending))
                stack.pop()
        elif char == ";":
            returns.pop(len(stack), None)
        elif char.isascii() and (char.isalpha() or char == "_"):
            end = index + 1
            while end < len(source) and source[end].isascii() and (source[end].isalnum() or source[end] == "_"):
                end += 1
            if source[index:end] == "return":
                returns[len(stack)] = line
            index = end
            continue
        elif not (char.isascii() and (char.isspace() or char.isdigit() or char in "@.,:=+-*/<>!&|%?^~")):
            diagnostics.append(explain(ErrorCode.TOKEN, line))
        index += 1
    if comment_depth and len(diagnostics) < 16:
        diagnostics.append(explain(ErrorCode.OPEN_COMMENT, comment_line))
    if stack and len(diagnostics) < 16:
        diagnostics.append(explain(ErrorCode.DELIMITER, stack[-1][1]))
    return tuple(diagnostics)


def explain_compiler(log: str) -> Diagnostic:
    """Summarize bounded compiler text without returning paths or source excerpts."""
    if type(log) is not str:
        raise ValueError("compiler_diagnostic_text_required")
    head = log[:8192]
    low = head.lower()
    match = re.search(r"(?:ERROR:\s+[^:\n]+:|fixture\.wgsl:)([0-9]{1,6})(?=:)", head)
    line = int(match[1]) if match else None
    if "undeclared" in low or "unknown identifier" in low:
        code = ErrorCode.UNDECLARED
    elif "semicolon" in low or "expected ';'" in low or "expected `;\x60" in low:
        code = ErrorCode.TERMINATOR
    elif "type mismatch" in low or "cannot convert" in low or "no matching overloaded" in low:
        code = ErrorCode.TYPE
    elif "syntax error" in low or "expected" in low:
        code = ErrorCode.TOKEN
    else:
        code = ErrorCode.COMPILER
    return explain(code, line)


class FixtureId(StrEnum):
    GLSL_VULKAN = "vulkan_glsl_checker"
    GLSL_ES = "webgl2_essl_checker"
    HLSL = "hlsl_checker"
    WGSL = "wgsl_checker"


@dataclass(frozen=True)
class ShaderFixture:
    id: FixtureId
    language: Language
    profile: str
    source: str
    broken: str
    expectation: str


_VULKAN = """#version 450
layout(location = 0) out vec4 colour;
float mask(vec2 p) {
    return p.x < 8.0 && p.y < 8.0 ? 1.0 : 0.0;
}
void main() {
    float v = mask(gl_FragCoord.xy);
    colour = vec4(v, v, v, 1.0);
}
"""
_ES = """#version 300 es
precision highp float;
out vec4 colour;
float mask(vec2 p) {
    return p.x < 8.0 && p.y < 8.0 ? 1.0 : 0.0;
}
void main() {
    float v = mask(vec2(gl_FragCoord.x, 16.0 - gl_FragCoord.y));
    colour = vec4(v, v, v, 1.0);
}
"""
_HLSL = """float4 main(float4 position : SV_Position) : SV_Target {
    float v = position.x < 8.0 && position.y < 8.0 ? 1.0 : 0.0;
    return float4(v, v, v, 1.0);
}
"""
_WGSL = """@fragment
fn main(@builtin(position) position: vec4<f32>) -> @location(0) vec4<f32> {
    let v = select(0.0, 1.0, position.x < 8.0 && position.y < 8.0);
    return vec4<f32>(v, v, v, 1.0);
}
"""
_EXPECTED = "For a full 16 × 16 target, white in the upper-left 8 × 8 pixels, black elsewhere, opaque."
SHADERS = (
    ShaderFixture(FixtureId.GLSL_VULKAN, Language.GLSL, "GLSL 4.50 / Vulkan 1.1", _VULKAN,
                  _VULKAN.replace(": 0.0;", ": 0.0", 1), _EXPECTED),
    ShaderFixture(FixtureId.GLSL_ES, Language.GLSL, "GLSL ES 3.00 standalone fragment syntax", _ES,
                  _ES.replace(": 0.0;", ": 0.0", 1), _EXPECTED),
    ShaderFixture(FixtureId.HLSL, Language.HLSL, "HLSL entry main translated to Vulkan 1.1 SPIR-V", _HLSL,
                  _HLSL.replace("1.0);", "1.0)", 1), _EXPECTED),
    ShaderFixture(FixtureId.WGSL, Language.WGSL, "WGSL fragment via Naga WASI", _WGSL,
                  _WGSL.replace("1.0);", "1.0)", 1), _EXPECTED),
)


@dataclass(frozen=True)
class Compilation:
    id: FixtureId
    profile: str
    validator: str
    status: str
    valid_fixture_accepted: bool | None = None
    negative_fixture_rejected: bool | None = None
    diagnostic: Diagnostic | None = None
    spirv_sha256: str | None = None


def _finish(fixture: ShaderFixture, validator: str, positive: int, negative: int, log: str,
            spirv: str | None = None) -> Compilation:
    return Compilation(fixture.id, fixture.profile, validator,
                       "fixture_pair_passed" if positive == 0 and negative > 0 else "unexpected_compiler_result",
                       positive == 0, negative > 0, explain_compiler(log) if negative > 0 else None, spirv)


def compile_glslang(key: FixtureId, binary: Path | None) -> Compilation:
    """Only vetted fixture IDs and a pinned native compiler can reach the process boundary."""
    fixture = next((item for item in SHADERS if item.id is key and item.language is not Language.WGSL), None)
    if fixture is None:
        raise ValueError("known_glslang_fixture_required")
    if binary is None:
        return Compilation(key, fixture.profile, "glslangValidator", "not_run_validator_missing")
    try:
        if not binary.is_file():
            return Compilation(key, fixture.profile, "glslangValidator", "not_run_validator_unavailable")
        with binary.open("rb") as stream:
            program = stream.read(16 * 1024 * 1024 + 1)
        if sha256(program).hexdigest() != GLSLANG_SHA256:
            return Compilation(key, fixture.profile, "glslangValidator", "not_run_validator_digest_mismatch")
        with TemporaryDirectory(prefix="vjsmag-glslang-") as directory:
            executable = Path(directory) / "glslangValidator"
            executable.write_bytes(program)
            executable.chmod(0o500)
            metadata_run = subprocess.run([str(executable), "--version"], env={"LC_ALL": "C"}, cwd=directory,
                                          capture_output=True, timeout=5, check=True)
            version = metadata_run.stdout.decode("utf-8", "replace").splitlines()[0][:128]
            args = ["-S", "frag"]
            if key is not FixtureId.GLSL_ES:
                args.extend(("-V", "--target-env", "vulkan1.1", "-o", "fixture.spv"))
            if key is FixtureId.HLSL:
                args.extend(("-D", "-e", "main"))
            path = Path(directory) / "fixture.frag"
            results = []
            artifact = None
            for source in (fixture.source, fixture.broken):
                path.write_text(source, encoding="utf-8")
                completed = subprocess.run([str(executable), *args, path.name], cwd=directory, env={"LC_ALL": "C"},
                                           capture_output=True, timeout=8, check=False)
                results.append(completed)
                output = path.with_suffix(".spv")
                if completed.returncode == 0 and artifact is None and output.is_file():
                    artifact = sha256(output.read_bytes()).hexdigest()
            good, bad = results
            if good.returncode < 0 or bad.returncode < 0:
                return Compilation(key, fixture.profile, version, "validator_process_failed")
            if good.returncode == 0 and key is not FixtureId.GLSL_ES and artifact is None:
                return Compilation(key, fixture.profile, version, "validator_artifact_missing")
            log = (bad.stdout + bad.stderr)[:8192].decode("utf-8", "replace")
            return _finish(fixture, version, good.returncode, bad.returncode, log, artifact)
    except (OSError, IndexError, subprocess.SubprocessError):
        return Compilation(key, fixture.profile, "glslangValidator", "not_run_or_validator_unavailable")


def validate_naga(wasm: Path | None) -> Compilation:
    """Validate fixed WGSL fixtures with fuel, a memory limit and stdin-only WASI."""
    fixture = next(item for item in SHADERS if item.id is FixtureId.WGSL)
    name = "naga-wasi-cli 0.1.0"
    if wasm is None:
        return Compilation(fixture.id, fixture.profile, name, "not_run_validator_missing")
    try:
        version = metadata.version("wasmtime")
        if version != "31.0.0":
            return Compilation(fixture.id, fixture.profile, name, "not_run_wasmtime_version_mismatch")
        wt = import_module("wasmtime")
        name += f" / Wasmtime {version}"
    except (ModuleNotFoundError, metadata.PackageNotFoundError):
        return Compilation(fixture.id, fixture.profile, name, "not_run_wasmtime_missing")
    try:
        if not wasm.is_file():
            return Compilation(fixture.id, fixture.profile, name, "not_run_validator_unavailable")
        with wasm.open("rb") as stream:
            binary = stream.read(4 * 1024 * 1024 + 1)
    except OSError:
        return Compilation(fixture.id, fixture.profile, name, "not_run_validator_unavailable")
    if sha256(binary).hexdigest() != NAGA_SHA256:
        return Compilation(fixture.id, fixture.profile, name, "not_run_validator_digest_mismatch")
    config = wt.Config()
    config.consume_fuel = True
    engine = wt.Engine(config)
    try:
        module = wt.Module(engine, binary)
        with TemporaryDirectory(prefix="vjsmag-naga-") as directory:
            path = Path(directory)
            input_file, output, error = (path / filename for filename in ("fixture.wgsl", "stdout", "stderr"))
            statuses = []
            for source in (fixture.source, fixture.broken):
                input_file.write_text(source, encoding="utf-8")
                store = wt.Store(engine)
                store.set_fuel(20_000_000)
                store.set_limits(memory_size=96 * 1024 * 1024, instances=1, memories=1)
                wasi = wt.WasiConfig()
                wasi.argv = ["naga", "--stdin-file-path", "fixture.wgsl"]
                wasi.stdin_file = str(input_file)
                wasi.stdout_file = str(output)
                wasi.stderr_file = str(error)
                store.set_wasi(wasi)
                linker = wt.Linker(engine)
                linker.define_wasi()
                instance = linker.instantiate(store, module)
                try:
                    instance.exports(store)["_start"](store)
                    statuses.append(0)
                except wt.ExitTrap as exit_status:
                    statuses.append(exit_status.code)
            with error.open("rb") as diagnostic:
                log = diagnostic.read(8192).decode("utf-8", "replace")
            return _finish(fixture, name, statuses[0], statuses[1], log)
    except (OSError, wt.WasmtimeError, wt.Trap):
        return Compilation(fixture.id, fixture.profile, name, "validator_sandbox_failed")
