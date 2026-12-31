# Interactive audiovisual art

Issue [#44](https://github.com/VJsMag/model/issues/44) adds reusable Python contracts and a synthetic rehearsal tool. The simulator carries one coarse scalar per input sample through calibration, filtering, mapping, arbitration, a simulated audiovisual frame and a feedback cue. Frame values are normalized artistic parameters. This module has no device, recording, networking, graphics or audio playback adapters.

## Choose a sensing method

The [typed taxonomy](../src/vjsmag/interaction_taxonomy.py) separates measurement techniques from interaction patterns. Run `python -m vjsmag.interaction_fixtures taxonomy` to export both.

| Technique | What it can describe | What to check in rehearsal |
| --- | --- | --- |
| Ambient sensing | Illuminance in lux or temperature in degrees Celsius over time | Sample stable conditions first. Check sensor drift, placement and whether the artwork changes the measured environment. |
| Depth camera | Coarse range from a bounded field of view | Check near and far reference distances, occlusions, invalid returns and materials that give unstable depth. |
| LiDAR | Coarse range for a chosen scan geometry | Check scan density, surface reflectivity and whether small moving objects disappear between observations. |
| Motion tracking | Aggregate speed in a zone, expressed in metres per second when calibrated | Test confidence changes, a gap in coverage and reacquisition. The model accepts no persistent track or identity. |
| Optical flow | Apparent aggregate image motion in pixels per second | Compare frame rates. Camera motion, projection, light changes and low texture can all change apparent motion. A scene scale or physical velocity would require separate evidence. |
| Infrared | A normalized infrared level or a device-produced range | Distinguish intensity from range. Compare behavior under the anticipated ambient light and materials. |
| Capacitive sensing | A normalized contact or near-touch feature | Test baseline drift, repeated contact and different ways of reaching or touching. Offer an accessible alternative. |
| Microcontroller and serial | Board and firmware revision, clock basis, framing and message revision | Rehearse a disconnect, restart and malformed or late sample at the boundary. The simulator starts after decoding. |
| MIDI and OSC | An intentional normalized controller value with one MIDI channel and CC or one literal OSC address | Check what happens when two controls disagree. These declarations are labels. They open no MIDI device, serial port or network socket. |

## Build the loop

1. **Declare the input.** Use `Sensor` for modality, feature and unit, exact device revision and planned periodic or event-driven cadence. `Calibration` records a separate calibration revision tied to the device revision, reference, input and calibrated ranges, and declared standard uncertainty. It applies a linear reference conversion to the synthetic scalar. Out-of-range samples fall back. The planned noise sigma is an independent declaration in calibrated units.
2. **Choose what to suppress.** `Filter` applies a confidence threshold, bounded trailing median, exponential smoothing and deadband. Exponential smoothing uses `value += alpha × (median − value)` when the change exceeds the deadband. A gap, stale sample, out-of-range value, low confidence or loss of the current authorization or device epoch clears filter history. Reacquisition can require several consecutive stable samples. Event controls also expire after the declared freshness interval.
3. **Map to an artistic parameter.** `Mapping` checks calibrated units, clamps to the declared input range and transfers a normalized value with a linear, inverted or smoothstep curve. `Parameter` names a visual or sound parameter, an artistic intention, fallback, conflict tolerance and the mixing rule. A priority rule uses the highest-ranked available input, with 1 the highest rank. Equal-ranked conflicting values use the fallback. Mean combines available inputs. The conflict fallback rule uses the fallback when the spread exceeds tolerance and the mean otherwise.
4. **Describe rendering and feedback.** `Render` declares frame cadence, presentation delay and response target. Each simulated frame provides the resolved audiovisual values and a feedback cue with text for the active, shared-control, degraded or invitation state. The cue can be designed to work through text, sound or form. This rehearsal model emits neither pixels nor audio. The planned response target is an artistic or operational choice. Virtual timings are model outputs.

Start with a short invitation that explains what people can try, what visibly or audibly changes and how to opt out. Give someone who never enters the sensing zone a complete experience. An explicit control can provide an alternative to reaching, standing, moving quickly or making a precise gesture. Use captions, a text cue or another perceivable channel where a colour-only signal would be ambiguous. A shared response can reinforce a collective theme, while a priority control can be appropriate when participants need a predictable way to take turns. Rehearse with the intended audience before making accessibility claims.

Choose smoothing around the work's rhythm. Slow settling can communicate atmosphere or deliberation. A direct cause-and-effect gesture may need less filtering. Express the tradeoff as two observations, such as steady-state error and time to reach 90% of a known step. Treat which response feels meaningful as a design question. The simulator's presentation timestamps cannot verify how quickly a real screen, sound system or audience responds.

## Synthetic consent and data boundary

All depth, range, movement, infrared, contact and controller features require an opt-in window. Ambient inputs can also be marked opt-in. The caller supplies fictional operator consent separately from the sample stream for the exact channel, revision, purpose and time interval. No permission is inferred from silence, device presence or a sample. Revocation and expiry apply at presentation even if a frame was already latched. State cannot carry over a disconnect or a new opt-in epoch, and a delayed sample captured outside the current authorized window cannot be reused.

Only typed synthetic scalar traces belong in this API. It models audience consent for rehearsal and cannot authenticate a real consent record or independently determine the origin of a supplied scalar. There are no raw image, depth map, biometric template, person ID or trace-file ingestion contracts. Reports contain synthetic channel labels, aggregate quality metrics and simulated parameter values. They exclude sample payloads and counts of samples denied by the opt-in gate. They authorize no reuse of recordings, transmissions, equipment control or participant identification.

## Reproduce the evaluation

Use Python 3.12 from the repository's [locked setup](../README.md#offline-development).

```sh
python -m vjsmag.interaction_fixtures taxonomy
python -m vjsmag.interaction_fixtures evaluate > /tmp/interactive-av-evaluation.json
python -m pytest -q tests/test_interaction.py
```

| Synthetic trial | Result |
| --- | --- |
| Noisy ambient input around a known normalized reference of 0.50 | Rendered RMS deviation is 0.08634 without the filter and 0.00204 with a three-sample median and 0.5 smoothing coefficient. |
| Step from 0.20 to 0.80 | First presentation at or beyond 0.74 arrives after 58 ms unfiltered and 258 ms filtered. |
| Stable movement | First contribution p95 is 58 ms with the supplied capture, processing, frame wait and presentation assumptions. |
| Tracking loss | A low-confidence depth sample and one sequence gap are reported. The depth mapping falls back and requires consecutive stable samples to resume. |
| Missing inputs and dropped render frames | The missing depth channel stays unavailable as other admitted inputs continue. Two configured render frames are omitted from the dropped-frame run. |
| Conflicting controls | Simultaneous touch and MIDI values trigger the safe artwork fallback. Choosing MIDI priority instead gives the configured input precedence. OSC can drive a separate parameter. |
| Withdrawal and absent opt-in | Withdrawn or ungranted depth input contributes no new frames. With no opt-in on either audience channel, all mapped values use their fallback and latency is unobserved. |

Timestamps share a single virtual monotonic clock. For a first rendered contribution the simulator sums capture-to-arrival, configured filter processing, wait to latch and configured presentation delay. Quantiles use nearest rank. Smoothing delay is evaluated separately with the step fixture. A missing output or rejected sample adds no latency observation. Sequence gaps are observed discontinuities and can include events that later arrive out of order. Reported cadence deviation uses only consecutive sequence numbers within the same active device and consent epoch. No hardware sampling rate, participant response, physical latency or artistic effectiveness was verified.
