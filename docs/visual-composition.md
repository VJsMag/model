# Local visual composition review

The workstation analyzes operator-cleared VJ frames, projection artworks, motion graphics and installation documentation. The report describes the supplied display-referred raster. An installation photo represents a particular framing and exposure, and a projection render represents its source signal. Neither can establish measured room light, physical scale, visitor experience or projector calibration.

## Clear and analyze a local asset

Stage an 8-bit, full-range sRGB RGB raster in binary P6 PPM format. The format is deliberately bounded to one image per file, with an ordinary P6 header and maximum value 255. To use an already-cleared render from another format, normalize it in the reviewed local media workflow first and retain the original source revision. Preserve conversion, orientation and crop decisions in that source record. Decode occurs only after the rights check.

Admit the exact PPM bytes as a source snapshot in the journal and bind an artwork, footage or derivative media component to it. For a timed sequence, admit a UTF-8 manifest as the source snapshot. It commits both the contents and the coordinates of each attached raster:

```json
{
  "schema": 1,
  "profile": "srgb-rgb8-full",
  "frames": [
    {
      "file": "first.ppm",
      "sha256": "<SHA-256 of first.ppm>",
      "stream": 0,
      "ordinal": 10,
      "pts": 200,
      "time_base": "1/120"
    }
  ]
}
```

A packet supports up to eight PPM files next to its manifest. For a comparison, use frames from one stream and time base, with one raster size and increasing ordinals and PTS. Keep original footage and embedding artworks linked as rights components where applicable. Authorization is checked recursively through the journal. Grant `view`, `decode` and `analyze` on platform `visual-composition` for the workstation's exact purpose, territory and article scope. An optional model also requires `vision` for that same scope. Rights and source revisions are rechecked before model use and the final private write.

Create an owner-only request outside Git. Supply `source` and `component` as `{namespace, identifier, revision}` objects, `snapshot_sha256` for the PPM or manifest, an absolute `path`, `profile: "srgb-rgb8-full"`, and a `context` of `vj_frame`, `projection_artwork`, `motion_graphics` or `installation`.

```sh
"$workstation" --root "$state" composition \
  --request "$private/composition-request.json" --output "$private/composition-review.json"
```

The report includes the source and component revisions, exact byte hashes, frame shape, and time base where declared. The command prints only aggregate status. Still images have no temporal comparison. Output contains measurements and text, with image bytes retained in their original private storage.

## Measurements and interpretation

| Dimension | Evidence and review limit |
| --- | --- |
| Balance and hierarchy | Measurements use contrast from the modal border color plus edge activity as weights. The center, half-frame shares and busiest tile locate that activity. The tile is a candidate for emphasis. |
| Contrast and color | Relative luminance comes from the sRGB transfer and BT.709 coefficients. The 5th–95th percentile span and full span help distinguish overall contrast from sparse highlights. HSV hue bins on sufficiently bright, saturated samples expose approximate nearby or opposing hue groups. |
| Symmetry and asymmetry | Compare sampled RGB values under left–right and top–bottom reflection. An agreement description also requires centered activity on the applicable axis and visible structure. |
| Rhythm and texture | Luminance and color-edge profiles can show repeat periods across a frame. Local edge density describes sample-scale texture. These cues do not measure tempo or audio synchronization. |
| Negative space | Quiet samples connected to the modal-color border suggest a possible figure–ground reading. The report qualifies that reading, since framing and intent require a person to interpret. |
| Depth and abstraction | Shared center-out tone bands can suggest layering. Strong axial edges can support a geometric reading. Both are review hypotheses tied to raster evidence. |
| Movement | Compare RGB code differences and contrast-weighted centroids between exact sample times. Changed-area fraction uses a normalized RGB threshold of 0.10. A cut, lighting change, moving camera or moving content can produce similar changes. |

The longest sampled dimension is 128 pixels. The deterministic reduction averages RGB codes over boxes. Features describe this reduced raster and can miss sub-grid details or change with framing. Pixel measurements use relative display values. They provide no calibrated luminance, scene reconstruction or artistic quality score.

## Optional local vision worker

Use `--vision "$private/vision.json"` with an operator-approved, independently isolated worker already running on an owner-only Unix socket. The config has the absolute `endpoint` socket path and `model_sha256` of the approved artifact. The operator verifies the worker, the weights and their license, and configures OS isolation with no external egress or input retention. The adapter opens an AF_UNIX connection to the selected same-owner endpoint. The worker's returned digest is a protocol check against the configured identity. Operator verification establishes what was loaded.

The protocol is a network-byte-order 32-bit length followed by UTF-8 JSON. The bounded request includes the sample dimensions and RGB bytes in base64, the original and sampled frame digests, the approved model digest, and a closed cue vocabulary with evidence references. The worker chooses up to 12 items and returns only `model_sha256`, `frame_sha256`, and `suggestions` as an array of objects with `cue` and `evidence`. Replies are capped at 8192 bytes and the call has a 15-second deadline. A cue without the correct measurements for that exact frame is rejected. Accepted options use the repository's fixed review wording and remain model candidates. The worker receives no source title, path, identity request, prompt from the artwork, or metadata unrelated to the sample.

## Evaluate and review

```sh
PYTHONHASHSEED=0 TZ=UTC uv run --offline --locked --no-sync \
  python -m vjsmag.composition_benchmark
```

Pass `--fixtures "$private/fixtures"` to save the generated stills as PPM files in an existing owner-only directory outside Git. The synthetic timing fixtures are also generated in code from explicit PTS and time bases. The benchmark checks positive evidence and targeted forbidden cues on 18 stills, compares a shifted frame pair against a static pair, and challenges the structured vision-response gate with nine mock responses. Independent human review and real vision model execution are **NOT EXECUTED**. [Recorded synthetic results](visual-composition-results.json)

For independent review, show each reviewer the authorized source at its declared framing and time interval, plus anonymized candidate descriptions. For each description, have the reviewer choose **pass**, **fail**, or **insufficient context** on each criterion below and note the relevant frame or region. Use two reviewers where feasible and retain disagreements. Reveal the method after scoring. Treat unsupported identity, actual motion from a single still, invented units, and unqualified claims of intent or merit as failures.

| Criterion | Reviewer decision |
| --- | --- |
| Visible support | Mark whether the cited pixels actually support the described contrast, distribution, repetition, texture or color. |
| Bounds | Mark whether the claim stays within the stated frame, region, exposure representation and sample times. |
| Interpretive nuance | Mark whether readings such as negative space, hierarchy, depth and abstraction are qualified and permit plausible alternatives. |
| Privacy and attribution | Mark whether the language avoids identification, sensitive inference and unsupported attribution, genre classification or historical influence. |
