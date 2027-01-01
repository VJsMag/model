# Local technical diagram review

Use the workstation to convert a cleared signal-flow diagram, media-server routing diagram, network topology, projection layout, stage plan or equipment schematic into a private, pixel-addressed graph. The selected diagram kind describes the source. It gives the extractor no authority to infer a protocol, room dimension or connection.

## Prepare a diagram

Start with a high-contrast, light-background binary P6 PPM in full-range sRGB RGB8. If the source uses another format, normalize a cleared copy locally and retain the original revision and any crop or orientation changes in the source record. This input supports dimensions from 64 to 1600 pixels per side and up to 1.6 million pixels. A bounded extractor detects rectangular outlines, then runs English OCR on the box interiors. It traces isolated strokes between box borders. Direction requires a continuous path and a single filled arrowhead that approaches one terminal straight on. Other geometry may remain visible as an unresolved stroke.

Stage the exact raster bytes and request as owner-only files in an owner-only directory outside Git. Admit the raster SHA-256 as a source snapshot and bind its media component in the trusted local journal. Grant `view`, `decode` and `analyze` on platform `diagram-review` for the configured purpose, territory and article scope. Add `vision` for that same scope only if an approved worker will receive the image. Components of composite media must also permit the requested uses. [Local workstation and trusted reviewers](local-workstation.md)

Install the optional native Python dependencies into the workstation Python environment from an approved, already-populated wheelhouse. Use a platform wheel matching the Python and OS. The command below uses the lock verified on Linux x86-64 with Python 3.12. Install the trusted system Tesseract 5 and English data at `/usr/bin/tesseract` and `/usr/share/tesseract-ocr/5/tessdata`. The system also needs `/usr/bin/prlimit`. The OCR process receives a generated grayscale raster over standard input. It runs under the workstation account with time, address space and output limits. Provision and audit these system packages independently. Core workstation commands run without the optional profile.

```sh
uv pip install --offline --no-index --find-links "$approved_wheelhouse" \
  --python "$workstation_python" --require-hashes --only-binary :all: \
  -r packaging/diagrams/requirements.txt
```

A request first uses an empty terminal catalog to inspect the visible diagram. Replace the synthetic keys, path, digest and kind with the admitted private input.

```json
{
  "source": {"namespace": "fixture", "identifier": "drawing", "revision": "r1"},
  "component": {"namespace": "fixture", "identifier": "artwork", "revision": "r1"},
  "snapshot_sha256": "<SHA-256 of exact PPM bytes>",
  "path": "/absolute/private/path/drawing.ppm",
  "kind": "signal_flow",
  "profile": "srgb-rgb8-full",
  "terminals": []
}
```

Supported `kind` values are `signal_flow`, `media_server_routing`, `network_topology`, `projection_layout`, `stage_plan` and `equipment_schematic`.

```sh
"$workstation" --root "$state" diagram \
  --request "$private/diagram-request.json" --output "$private/diagram-review.json"
```

The report links the exact source and component revisions and hashes to the graph. Every node and stroke has a region in source raster pixels with a top-left origin and half-open rectangles. Label regions and OCR confidence, contact positions, the approximate centerline and the detected arrowhead region remain separate fields. A low-confidence, partly obscured or ambiguous label has a null value and a status. OCR confidence is a recognizer score and requires human review. Directionless, forked, interrupted or crossed strokes keep their candidate contact regions with null directed endpoints. Successful output is an owner-only JSON file created at a new path. Standard output contains counts and status. Access denial exits 3, invalid input or OCR execution failure exits 2, and missing OpenCV exits 4. If Tesseract is absent, geometry can still be reviewed and OCR is marked unavailable.

## Check terminals against reviewed specifications

To validate a visible arrow, supply the two independently reviewed terminal descriptions in `terminals`. Each object has `visible_label`, `model`, `firmware`, `port_name`, `direction` (`out` or `in`), `protocol`, `revision`, `essence`, `connector`, `transport` and `binding`. Use the protocol and interface values of [the typed signal graph](../src/vjsmag/signal_types.py). The reviewed claim must use the exact statement from [`Terminal.claim()`](../src/vjsmag/diagram_validation.py), pin the same firmware in `product_version` and link to an independently admitted manufacturer document, official documentation or standard. Supply its current workstation evidence binding ID. The underlying document needs viewing rights for the current `local-workstation` scope. The diagram and any output from OCR or a vision worker confer no source authority.

A unique, exact OCR label and a single observed contact at each end are required for pin mapping. Multiple contacts require independently localized port labels before the diagram can support such a mapping. The report retains the visible arrow and records either `declared_interfaces_consistent`, a conflict with two current citations, or `insufficient_reviewed_terminal_evidence`. Interface consistency covers the reviewed direction, protocol, essence, revision, connector and transport of those terminals. Results do not establish link negotiation, signal format, clock lock, electrical or optical limits, or field behavior. The diagnostic list ranks reversible document checks and supplies a stopping condition. Regard nested symbols, unlabeled buses, specialized electrical symbols, cropped drawings and links that depend on color or a legend as human review tasks. A single raster cannot distinguish a missing source from a frozen or intentionally static feed.

## Optional local vision review

Pass `--vision "$private/vision.json"` with an operator-approved, already running worker at an absolute owner-only Unix socket and the approved artifact's `model_sha256`. Use the [local vision transport and operator isolation requirements](visual-composition.md#optional-local-vision-worker). The request uses task `diagram_review_flags`. It includes a bounded thumbnail of at most 384 pixels per side, the original raster hash and dimensions, and known node and stroke IDs with source regions. The worker's response has exactly `model_sha256`, `frame_sha256`, and `flags` with up to 24 `{id, action}` rows. Actions are `verify_arrow`, `verify_junction`, `verify_endpoint` and `verify_label`. Any accepted flag uses a fixed local review instruction for a known region. The worker cannot provide OCR text, add a node or edge, alter a port declaration or approve a report. Rights are rechecked before worker use and the final atomic write. The operator manages deletion of existing reports after a withdrawal.

## Reproduce the synthetic evaluation

```sh
PYTHONHASHSEED=0 TZ=UTC "$workstation_python" -m vjsmag.diagram_benchmark
```

An optional `--fixtures "$private/fixtures"` writes the generated PPMs to an existing owner-only directory outside Git. Ground truth in the fixture generator specifies every rectangle, readable transcription and directed edge. Score node matches at intersection-over-union of at least 0.78, exact label transcription among readable gold labels, and exact ordered source/sink matches. Duplicate and spurious edges count against precision. Report correct abstentions separately for uncertain direction and unreadable text. The labels-only baseline has no geometry or directed edges. [Recorded synthetic results](technical-diagram-results.json)

Run the same command with `--timings` to compare boxed OCR with and without stroke tracing. Four paired rounds over the 14 synthetic diagrams on a Linux x86-64 AMD EPYC 9V74 cloud host gave a p50/p95 of 246/586 ms for OCR only and 249/530 ms with graph extraction. The paired median difference was below 1 ms amid substantial run-to-run variance. This wall-clock measurement includes OCR startup and excludes file loading, evidence review and optional vision. It is an exploratory comparison on shared hardware.

For independent review, show reviewers the authorized original and coordinate overlays. Score only the labels and endpoints supported by those pixels. Check each declared interface against its cited revision. Include diagrams that use familiar shorthand, crossing conventions, similar model numbers and unclear labels to challenge the limits of the grammar. Private held-out diagrams, real vision inference and timed missing-feed versus frozen-feed diagnoses are **NOT EXECUTED**. These synthetic stills establish neither production readiness nor broader video and audio acceptance. [Issue #28](https://github.com/VJsMag/model/issues/28) · [Issue #50](https://github.com/VJsMag/model/issues/50)
