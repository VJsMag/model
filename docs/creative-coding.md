# Creative coding and real-time graphics

Issue [#45](https://github.com/VJsMag/model/issues/45) adds version-scoped knowledge, synthetic graphics references, shader diagnostics and coding evaluation cases. Python 3.12 remains the application language. Rust remains available for a measured native bottleneck. C++, JavaScript, TypeScript, GLSL, HLSL and WGSL describe relevant creative workflows and target environments. The package adds no runtime dependency.

## Reproduce the offline checks

Use the repository's [locked development environment](../README.md#offline-development).

```sh
python -m vjsmag.graphics_cli knowledge
python -m vjsmag.graphics_cli reference
python -m vjsmag.graphics_cli cases
python -m vjsmag.graphics_cli answer-key
printf '%s\n' '[["shader-terminator","stage_syntax","compiler"]]' | python -m vjsmag.graphics_cli grade
python -m vjsmag.graphics_cli diagnose coordinate_convention_mismatch
python -m vjsmag.graphics_cli check-shaders
python -m pytest -q tests/test_graphics.py
```

The 14 coding cases score a diagnosis and the check that could validate it separately. The cases cover shader syntax, coordinate and depth conventions, bindings, feedback, pass ordering, seeding, particle time steps, ray limits, glyph layout, frame-time regression and portability. The prompts and answer key are synthetic.

`inspect-shader` accepts UTF-8 text up to 16 KiB on standard input and only inspects the text. It checks balanced delimiters, comments, a restricted set of directives and plain return statement terminators. It has no compiler launch path. Use actual compiler diagnostics for language semantics, resource bindings and stage link validation. The error explainer returns a category, an available line number and a suggested check without echoing paths or source excerpts.

## Exact release and backend knowledge

`graphics_knowledge.TARGETS` names documentation or rehearsal leads. The listed release labels select a scope for review. Resolve exact installed builds and specification snapshots before making feature claims.

| Environment | Version target | What to pin before giving advice |
| --- | --- | --- |
| Processing | 4.3 | Java mode, P2D/P3D, Java runtime, GPU and shader stage |
| p5.js | 1.11.3 | WebGL renderer, browser build, pixel density and GLSL ES profile |
| openFrameworks | 0.12.0 | Compiler, ABI, renderer, addon revisions and texture target |
| Hydra | hydra-synth 1.3.29 | Package versus editor, browser build, previous/current buffer ownership |
| TouchDesigner | 2023.12000 documentation target | Exact installed build, operators, license tier and renderer |
| WebGL | 2.0 | Browser build, GLSL ES 3.00, extensions and format capabilities |
| WebGPU | 1.0 specification target | Specification snapshot, WGSL validator, browser or wgpu revision, device features and limits |
| Unreal Engine | 5.4.4 | RHI, material domain, feature level and plugin build |
| Unity | 6000.0.23f1 | Built-in, URP or HDRP and exact package, graphics API and build target |
| Notch | 1.0 documentation target | Exact Builder build, node capability and exported playback environment |
| Shader environments | GLSL 4.50, GLSL ES 3.00, HLSL shader model 6.0 and WGSL 1.0 target | Exact compiler profile, stage, entry point, adapter and downstream creation or rendering checks |

Use `scoped_question` to add backend and shader profile to the existing release, environment and topic. `evidence_answer` reuses the [versioned software catalogue](software-catalog.md) and its private evidence journal. A nearby release or an unchecked backend stays unknown. The source leads confer no reviewed status. `portability` checks declared device features and texture limits for an exact scope. Its strongest result is eligibility for backend validation. Rendering warrants a separate test.

## Deterministic reference scenes

`run_reference` dispatches built-in operations from a typed workload. It accepts scene identifiers, raster dimensions, a seed, frame count and ray step bound. Runs are limited to 64 × 64 pixels, 24 frames, 16 particles and 48 ray steps per pixel. The CPU evaluator has no source, callback, device, model, filesystem or network inputs. It holds pixel bytes in memory and the CLI returns hashes, coarse probes and work counts.

| Scene | Expected behavior | Independent check |
| --- | --- | --- |
| Coordinate checker | The upper-left 8 × 8 pixels of a 16 × 16 target are white. The other quadrants are black. | Pixel (7, 7) is white, (8, 0) and (0, 8) are black. Convert WebGL's bottom-left fragment origin at one boundary. |
| Particles and fixed-step animation | Seeded particles advance on fixed ticks. A two-pixel square moves two pixels per tick in the animation example. | Compare state at equal ticks. A drawing cadence change should preserve the sequence from the simulation clock. |
| Noise texture | Two seeded, tiled octaves form a continuous grayscale field. | Compare fixed-coordinate samples, then change only the seed. Avoid equating a deterministic seed with perceptual quality. |
| Feedback | The current impulse is white while the old impulse fades by three quarters per tick. | At tick 3 the centre row begins with intensities 107, 143, 191 and 255. Previous and current textures swap roles after each pass. |
| Signed distance and ray marching | `length(point) − 0.55` is negative inside the sphere. The orthographic march renders a round silhouette and a black miss. | Probe centre, surface and exterior. At 16 × 16 the centre pixel is 253 and a corner is 0. A one-step budget misses all probes in the fixture. |
| Generative bitmap typography | An original 5 × 7 mark keeps an 11-pixel shape while seeded placement changes. | Check glyph advance, raster density and atlas coordinates independently when moving to real typography. |
| Two-pass texture composite | A producer creates a horizontal gradient. A separate consumer inverts it. | Left edge 255, right edge 0. The pass graph rejects uninitialized reads and same-texture read/write aliases. |

The render graph covers ordered reads, writes, initial contents and nominal unaliased texture allocation. Actual GPU resource state transitions, multisample resolves, the texture format's physical allocation and engine-specific scheduling require backend validation. The coordinate helpers separate raster origin, clip Y and perspective depth. They assume the declared viewport transform, so a flipped Vulkan viewport or different engine projection needs its own scope.

## Optional shader validation

The fixtures describe the same asymmetric fragment pattern in desktop-style Vulkan GLSL, GLSL ES for WebGL 2, HLSL and WGSL. Each has a deliberately broken counterpart. Baseline CI checks them lexically and runs the CPU numeric probes. A separate opt-in check uses pinned local tools with no downloads at run time.

| Tool | Preflight provenance | What the check establishes |
| --- | --- | --- |
| Native glslangValidator | Debian amd64 package `glslang-tools_15.1.0+1.4.309.0-1_amd64.deb`, file SHA-256 `3a4fb1feabbe3f2a61a42f067d67c0d2ee6a982ea863fb02c66b7aa271f830eb`. The binary reports glslang 15.2.0. [Package directory](https://deb.debian.org/debian/pool/main/g/glslang/) | Validates standalone GLSL ES and compiles the Vulkan GLSL and HLSL stages to SPIR-V. |
| Naga WASI | `naga-wasi-cli@0.1.0`, extracted `package/wasi/naga.wasm` SHA-256 `8728b3a7c3b94f3860fd03f5722b3bba3857379e6dce4eed181592e0b9c7996a`, Wasmtime Python 31.0.0. [Package archive](https://registry.npmjs.org/naga-wasi-cli/-/naga-wasi-cli-0.1.0.tgz) | Validates WGSL in WASI with 20 million units of fuel, a 96 MiB linear-memory limit and only synthetic stdin and diagnostic streams. |

Provision the optional files separately in an authorized tools directory. For example, extract the Debian binary with `dpkg-deb -x` and the named WASM member with `tar -xzf`. In an isolated local tools directory, Wasmtime can be prepared with `uv pip install --only-binary=:all: --no-deps --target "$graphics_tools/python" wasmtime==31.0.0`. Use the checksums above to verify the artifacts. The following commands need only local files.

```sh
export PYTHONPATH="$graphics_tools/python"
export VJSMAG_GLSLANG="$graphics_tools/usr/bin/glslangValidator"
export VJSMAG_NAGA_WASM="$graphics_tools/package/wasi/naga.wasm"
python -m vjsmag.graphics_cli check-shaders \
  --glslang "$VJSMAG_GLSLANG" --naga-wasm "$VJSMAG_NAGA_WASM" --require-compiled
python -m pytest -q tests/test_graphics.py
```

The native compiler receives only bundled fixture literals. Its exact binary is checked and copied to temporary scratch before launch, with a cleared environment except for locale and a timeout. It is not a general-purpose sandbox. The WASI validator receives no preopened filesystem, environment or network capability. Shader bytecode is never launched by either path. Validation covered all four positive/negative fixture pairs with these tools. GPU execution, browser link/render checks, DXIL validation and results in named creative hosts remain unmeasured.

## Frame time and performance

```sh
python -m vjsmag.graphics_cli benchmark sphere_ray_march --frames 16 --size 32 --hz 60 --machine local-reference
```

The benchmark performs one warmup, measures 48 frame kernel wall times across three runs and reports nearest-rank p50 and p95 in nanoseconds. It excludes setup, hashing, display and readback. A local CPython 3.12 x86-64 run of the 32 × 32 fixture measured roughly 1.9 ms p50 and 3.6 ms p95. These CPU values are examples, not CI acceptance thresholds. At 60 Hz the nominal frame interval is 16.67 ms. A CPU kernel below this interval leaves the rest of the real pipeline to be measured.

Use `compare_frames` for like-for-like profiles. Match workload, machine, runner, timing basis, warmup and sample count. Report clock units and separate CPU kernel wall time, GPU timestamps and presented-frame intervals. CI replays an exact regression case where p50 remains 10 ms and p95 grows from 10 ms to 19 ms, which exceeds the 60 Hz budget. It also checks bounded work counts. For a live graphics diagnosis, measure each pass at the target resolution and look for history bandwidth, additional texture samples, repeated dispatches, overdraw and pipeline creation before changing quality.
