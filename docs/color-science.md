# Color science and audiovisual image quality

Issue [#47](https://github.com/VJsMag/model/issues/47) adds deterministic Python color references, provenance-aware workflow and display reports, and three synthetic production pipelines. The APIs take explicit numeric samples or metadata and produce calculations and checks. A consistent workflow declaration describes its intended transforms. Display accuracy requires reviewed measurements of the exact unit, mode and conditions.

## Reproduce the reference checks

Use the repository's [locked setup](../README.md#offline-development).

```sh
python -m vjsmag.color_fixtures numeric
python -m vjsmag.color_fixtures workflows
python -m vjsmag.color_fixtures display
python -m vjsmag.color_fixtures knowledge
python -m pytest -q tests/test_color.py
```

The packaged [workflow schema](../contracts/color-workflow.schema.json) and [display schema](../contracts/color-display.schema.json) describe the two JSON reports. Register the workflow schema alongside the display schema for offline validation. Optional or unknown tags are represented by null. Schema validation checks shape. The Python contracts enforce revision and transform scope, compatible metadata and sampled-measurement review. Provenance records identify the basis, source revision, exact locator and SHA-256 snapshot.

## Color and signal references

| Area | Model and independent check |
| --- | --- |
| Primaries, white and conversion | `color_math` derives RGB↔XYZ from chromaticities and white normalization for BT.709/sRGB, P3-D65, BT.2020, ACES AP0 and AP1. Specify whether to preserve XYZ or apply Bradford adaptation across white points. An input white maps to neutral under the declared adaptation. BT.709 and sRGB share primaries. Their transfer functions are separate. |
| Transfer and gamma | Encode and decode linear, piecewise sRGB, nominal pure gamma 2.2 or 2.4, BT.709 OETF, PQ and the scene-side HLG OETF. Pure gamma 2.4 models an ideal zero-black power curve. PQ decodes to cd/m², while HLG here decodes to relative scene light. HLG display rendering needs an OOTF and viewing assumptions. |
| Referent and HDR/SDR | `RGBEncoding` distinguishes scene and display referents and relative and absolute values. A reference or scale change requires an explicit rendering intent. A supplied white can convert between relative and absolute display light. The teaching tone mapper uses `L/(W+L)` on luminance and scales the color components together. It is an illustrative curve, not a standardized output transform. |
| Gamut | Conversion preserves extended linear RGB. Choose preservation, rejection, channel clipping or compression toward a neutral value in the destination cube. The compression keeps the original linear luminance when it lies inside the cube's luminance interval. Saturated BT.2020 red falls outside the BT.709 cube and the report identifies the changed channels. |
| Range, matrix and depth | `color_signal` keeps primaries, transfer, Y′CbCr matrix, bit depth, quantization range, chroma sampling and siting separate. BT.709 and BT.2020 non-constant-luminance matrices use encoded RGB. For 8-bit limited range, RGB and luma use 16–235 and chroma uses 16–240 with centre 128. Wider legal codes scale by powers of two. Full range uses 0 to `2^n−1` with integer chroma centre `2^(n−1)`. Preserve physically representable excursions, reject them or count clamping explicitly. |
| Quantization | Packing rounds to the nearest code with ties up and reports quantization error separately from clipping. At a full-range normalized midpoint, 8-bit quantization has error +1/510 and 10-bit has +1/2046 in the reference case. Unknown range, transfer or bit depth remains unresolved even when a neighboring tag is present. |
| Chroma and scaling | The reference implements 4:4:4 and centred 4:2:2 and 4:2:0 area reduction with centred bilinear reconstruction. Cosited input needs a siting-aware reconstructor outside this implementation. Scaling uses pixel centres, edge extension and either bilinear or area box filtering. A black/white sRGB average is 0.735357 when filtered in linear light and encoded back, and 0.5 when averaged in code space. |
| Frame cadence | A bounded constant-rate planner samples source-frame intervals at destination frame centres. It reports repeated and omitted frames plus duration rounding. It performs no temporal blending, optical flow or variable-rate conform. |

Additional numeric checks include sRGB code 0.5 decoding to approximately 0.214041, PQ encoding 100 cd/m² at approximately 0.508078, the HLG scene knee decoding to 1/12, nominal black and superwhite probes, and neutral chroma after a centred checker reduction. Nonlinear reference transfer functions accept bounded code values. If an unpacked sample lies outside that domain, resolve the excursion policy before applying the transfer. Static mastering metadata and actual display measurements have distinct roles.

### Version and LUT handling

- **ACES 1.3.** Pin the exact input transform and viewing transform. AP0 interchange and AP1 working primaries are distinct. The reference implements primary conversion, not the complete ACES input and rendering transforms. [ACES 1.3 source](https://github.com/aces-aswf/aces-core/tree/v1.3)
- **ACES 2.0.0+2025.04.04.** Pin the exact output target and recheck highlight and gamut rendering when moving a project between major ACES versions. [ACES 2 release source](https://github.com/aces-aswf/aces/tree/v2.0.0%2B2025.04.04)
- **OpenColorIO 2.4.2.** Record the library version, config profile and digest, environment context, working space, look, display and view. The workflow examples have synthetic config pins. They produce numeric reference results without invoking ACES or OCIO. [OpenColorIO 2.4.2 source](https://github.com/AcademySoftwareFoundation/OpenColorIO/tree/v2.4.2)
- **LUTs.** Pin the source snapshot and the canonical table digest independently. `LutTable` evaluates bounded independent 1D curves or a bounded 3D table with trilinear interpolation and red as the fastest index. The input/output encodings and table domain are explicit. A versioned workflow separately records shaper order, slot and viewing intent. Domain clamping is a caller choice.

## Three sample workflows

| Workflow | Reference path | What to verify on an actual setup |
| --- | --- | --- |
| Camera capture to post-production | Decode synthetic limited-range BT.709 Y′CbCr, reconstruct centred chroma, apply the inverse OETF, convert linear BT.709 to AP1 with Bradford adaptation, then apply an explicit SDR review render. | Confirm the exact camera mode, input transform and working/config versions. Verify proxies and renders retain intended range and transfer tags. |
| Video playback to LED processor | Carry BT.2020 PQ and mastering metadata through a synthetic limited Y′CbCr to full RGB link. Compare player output and processor input at the boundary. | Verify actual matrix, primaries, HDR interpretation, range and processing mode. Separate the content's mastering peak and MaxCLL from measured wall luminance. |
| Shader rendering to projector | Scale a linear scene RGB image, apply an explicit gamma 2.4 review render and pinned demonstration LUT, then pack the projector link. | Confirm whether the shader, framebuffer or downstream device owns encoding. Check for duplicate transfer functions, LUT position, level mismatches and on-screen effects of optics and ambient light. |

`audit_workflow` reports unknown required tags, unplanned changes, loss and stage discontinuities. `audit_metadata` can isolate a lost subfield such as MaxCLL even when the mastering record itself remains present. A newly introduced tag records a difference and does not restore original source semantics.

## Documented capability and measured results

A display capability record can describe the declared input profiles and advertised peak for a named unit, firmware and mode. It provides no patch result. A measurement record separately binds that identity and input encoding to instrument and calibration dates, procedure and conditions, black and peak observations, reference white and expected/observed XYZ values for individual patches on one scale.

`assess_display` reports CIE76 differences for the sampled patches under an explicit caller-supplied tolerance. Synthetic results retain their synthetic label. A supplied measurement with actual provenance requires a current journal review, exact source revision and digest, matching locator, reproduced-test authority and an authorized source view before measured patch results are returned. Changing the mode, input encoding or measured record requires a new assessment. Withdrawing evidence removes the reviewed result. Measured patch outcomes describe the test scope. They do not establish whole-display accuracy, uniformity, repeatability or suitability under different viewing conditions. Store actual instrument logs and the [review journal](evidence-rights-journal.md) in authorized local storage outside Git.

All checked-in examples use synthetic data. Real cameras, LED walls, projectors, viewing conditions and ACES/OCIO host integrations were not measured or run.
