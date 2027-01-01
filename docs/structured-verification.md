# Structured reasoning and verification

The verification engine turns an operator's typed question into a finite dependency graph. Each plan uses existing review and rights decisions, typed assumptions and an allowlisted calculation recipe. The production CLI runs offline and produces a private candidate report for human review. It has no model, publication or device-control operation. [#39](https://github.com/VJsMag/model/issues/39) · [#54](https://github.com/VJsMag/model/issues/54)

## Supported questions

| Goal | Inputs | Conclusion |
| --- | --- | --- |
| `network` | `ndi-payload`, `aes67-payload` and `link-capacity` under one exact rig revision. Four scenario inputs specify payload bytes and overhead bytes independently for NDI and AES67. | The combined packetized bit rate and a comparison with the declared capacity. The model assumes full, steady packets and leaves bursts, retransmits and unlisted overhead unmeasured. |
| `projection` | Axial distance in metres, a positive throw ratio and a positive image aspect ratio. | Estimated width and height in metres, conditional on a planar fronto-parallel setup and the supplied inputs. It does not derive a homography or certify calibration. |
| `compatibility` | Exact media-server `output-mode` and `output-clock`, with corresponding `input-mode` and `input-clock` on a separately pinned receiver revision. | Compatible for the declared mode, or a mode or clock mismatch. Protocol and format are represented together, such as `ndi/1080p5994`. Undocumented values abstain. |
| `attribution` | An `artist-credit` supported by two eligible independent sources for the exact subject revision. | The reviewed attribution with both locators. Different attributions or duplicated source snapshots block the answer. |
| `investigation` | A `reported-premise` and an `independent-check` for one editorial subject revision. | Corroborated or refuted. Pending verification, conflicting findings and shared source lineage block the conclusion. |

A request can combine up to four goals. Decomposition is the deterministic expansion of these recipes. The caller supplies the typed goal and exact scope. The engine does not infer a device revision, event edition or assumption from prose. The existing workstation owns evidence admission. Use separate, human-reviewed source records and the appropriate rights grants. Identifiers, revisions, field names and provenance in a structured claim are checked before its value enters a calculation.

## Operator interface

Use an [initialized workstation](local-workstation.md) with an admitted bindings catalog. The verification registry is an owner-only JSON array outside Git. Each entry contains a `key` object with `subject`, `revision` and `field`, plus `binding_id`. Each ID must already exist in the workstation catalog. The journal must be able to resolve the current supporting evidence and exact index and view rights for the workstation's scope.

The corresponding reviewed claim statement is a JSON object with `subject`, `field` and `value`. Supply the subject revision as the journal claim's version. The engine preserves the independent source revision in every citation. Numeric values are exact decimal or rational strings with a unit from `bit/s`, `B`, `m` and `1`. Historical credits are reviewed text. Editorial values are `confirmed`, `refuted` or `pending`. The source registry cannot introduce a claim or grant rights.

A projection-only request uses scenario assumptions and an empty registry.

```json
{
  "goals": [
    {"id": "image", "kind": "projection", "evidence": [], "assumptions": ["distance", "lens", "shape"]}
  ],
  "assumptions": [
    {"id": "distance", "parameter": "distance", "value": {"value": "8", "unit": "m"}},
    {"id": "lens", "parameter": "throw_ratio", "value": {"value": "8/5", "unit": "1"}},
    {"id": "shape", "parameter": "aspect", "value": {"value": "16/9", "unit": "1"}}
  ]
}
```

For a network goal, provide the three evidence keys in table order and four assumption IDs ordered by the parameters `ndi_packet_payload`, `ndi_packet_overhead`, `aes67_packet_payload` and `aes67_packet_overhead`. A compatibility goal expects output mode, input mode, output clock and input clock in that order. A historical attribution uses one evidence key for the credit, with the registry supplying both supporting bindings. An investigation uses premise and independent-check keys.

```sh
python -m vjsmag.verify_cli --root "$state" --registry "$private/verification-registry.json" \
  --request "$private/request.json" --output "$private/verified-report.json"
```

Exit 0 writes the verified candidate. Exit 3 writes a structured abstention with a failure phase and code. Exit 2 reports invalid input or an unavailable environment. The console logs status codes only. The private output includes conclusion and intermediate values, operand dependencies, source revision and locators, and IDs for each request-supplied assumption. Assumption-based estimates carry their inputs as assumptions. The report's `verified_candidate` status applies to the recorded checks and still requires human judgment.

## Verification limits

The planner checks for unknown dependencies, cycles, unused steps and invalid input slots before reading evidence. The first pass collects currently eligible records and executes formulas with exact rational arithmetic. Packetization uses the existing signal budget calculator. Independent identities verify each numeric intermediate before it feeds another step. A second journal snapshot must match the first. The verifier then reproduces results and confirms the same citations and assumptions through the selected conclusions. A failure suppresses all intermediate and final values. There are at most two passes, 32 steps, 24 bindings, six candidate records per evidence slot and eight conclusions. A four-second deadline prevents completed work outside the time budget from being returned as verified. It does not interrupt an operating-system or SQLite call already in progress.

Independent corroboration requires distinct source series and distinct snapshot digests. Source reviewers still determine whether apparently distinct documents copy or depend on one another. The structured record exposes steps, testable premises and evidence locators. It contains no generated reasoning narrative.

## Benchmark protocol

```sh
export PYTHONHASHSEED=0 TZ=UTC
python -m vjsmag.verification_benchmark > verification-results.json
```

The benchmark judges exact outputs or correct abstention on 50 synthetic multidisciplinary cases. It includes a scripted direct-answer control over preloaded fixture records and an actual run of the deterministic verifier against a synthetic workstation journal. The scripted control uses payload-only network arithmetic, first-source attribution and single-sided editorial checks. It is an intentionally limited comparison for finding detectable failure modes, with no model involved. The verified route's latency includes journal checks and both passes. Client RSS is process high-water memory measured in separate strategy processes and includes fixture initialization. The scorecard records unsupported answers on negative cases and exact stop reasons.

The optional model comparison uses the same operator-provisioned loopback model for both strategies. Provide the workstation's approved local artifact manifest, profile and running service alias.

```sh
python -m vjsmag.verification_benchmark --approved-model-manifest "$private/approved-model.json" \
  --profile "$profile" --model-alias "$local_alias" > model-comparison.json
```

Both model arms receive only synthetic records and request inputs. The direct arm scores the bounded model response as a candidate. The tool-assisted arm supplies independently computed values and accepts a model response only if its structured values match them exactly. On a verifier abstention, the assisted arm stops before model dispatch. An unavailable approved endpoint preserves the NOT EXECUTED outcome. This optional comparison does not start a runtime or measure server RSS or VRAM. It assumes the operator has isolated the running server and matched it to the verified artifact. The current workstation had no approved model weights, so both real model arms were **NOT EXECUTED**.

## Results

The pinned run used Python 3.12.14 on Linux x86-64. The suite contains eight network cases, eight projection cases, eight compatibility cases, six attribution cases, six editorial cases, six combined tasks and eight adversarial cases. The [aggregate scorecard](../eval/structured-verification-results.json) records the source commit, host, per-domain counts, timings, memory and stop reasons.

| Strategy | Correct | False answers on abstention cases | p50 / p95 latency | Peak client RSS |
| --- | ---: | ---: | ---: | ---: |
| Scripted direct control | 29/50 | 9/16 | 0.0049 / 0.0256 ms | 18.74 MiB |
| Verified tools | 50/50 | 0/16 | 3.5998 / 13.2282 ms | 18.99 MiB |
| Direct model | NOT EXECUTED | — | — | — |
| Tool-assisted model | NOT EXECUTED | — | — | — |

The verifier reported the expected stop code on all 16 abstention cases. The timed interval covers preloaded fixture values for the control. For verification it covers scoped SQLite lookups and both passes. The measured latency difference therefore describes this control and the verification path. It cannot be used to estimate model overhead or generalize to held-out work.

Clean-checkout verification passed 227 Python tests, 264 subtests, both Rust tests, the repository guard, Ruff, mypy and the offline wheel build. Two unrelated optional graphics-compiler tests were skipped. The installed wheel passed a combined NDI/AES67 budget and projection question against a private synthetic workstation journal.
