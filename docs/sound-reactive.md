# Sound-reactive audiovisual planning

Issue [#48](https://github.com/VJsMag/model/issues/48) adds a Python reference for audio feature extraction, tempo and clock assessment, and bounded visual controls. The toolkit accepts in-memory samples or typed event records. It emits numeric features and rehearsal reports. The fixtures are programmatically generated tones, rectangular timing pulses, silence and seeded noise.

## Reproduce the checks

Use the repository's [locked offline setup](../README.md#offline-development).

```sh
python -m vjsmag.sound_fixtures evaluate
python -m vjsmag.sound_fixtures mappings
python -m vjsmag.sound_fixtures guides
python -m pytest -q tests/test_sound.py
```

The evaluator records analytic frequency and power errors, onset precision and recall, onset timing error, confirmation delay, tempo error and reacquisition, a simulated MIDI Clock phase and a modeled presentation schedule. It returns a nonzero exit code when a reference check fails. No recordings or audio attachments are needed.

## Audio features and clocks

| API | Reference behavior |
| --- | --- |
| `sound_dsp.fft` | Radix-2 transform for 2–8192 samples, negative forward exponential sign and inverse divided by N. Tests compare against a direct transform on complex samples. |
| `power_spectrum` and `band_energy` | A rectangular or periodic Hann window feeds one-sided powers. Double interior bin power and normalize by `N × sum(window²)`. Power is the mean-square full-scale fraction, with square root available as RMS. Bin spacing is `sample_rate / N`. Band selection uses bin centres over half-open ranges, including Nyquist at the final upper boundary when requested. A wider window reduces frequency spacing and increases the time covered by the feature. |
| `envelope_follow` | Rectify amplitude and use time constants for attack and release. A one-pole step uses `α = 1 − exp(−1/(sample_rate × τ))`. Zero seconds is instantaneous. A level envelope and a windowed RMS describe different features. |
| `detect_onsets` | Compare fast and slow causal RMS estimates, require an absolute level floor and consecutive above-threshold samples, and use hysteresis and a refractory interval. Warmup can suppress startup transients. The event names the first qualifying sample and the last sample needed to confirm it. |
| `track_tempo` and `estimate_tempo` | Use a consistent recent suffix of onset intervals and its median period. At a transition the tracker can withhold a grid until enough new intervals agree. The latest candidate is usable only after its decision boundary and for a short holdover. Subdivisions, compound metre and musical downbeats require additional evidence. |
| `midi_clock`, `beat_phase` and `plan_presentations` | Interpret observed MIDI Clock as 24 pulses per quarter note. Start anchors the grid to the first following accepted tick. Stop ends the grid, long gaps make it stale, and Continue without song position can establish tempo but leaves phase unknown. An irregular interval can expose ambiguous phase until a new Start. A render plan applies a supplied presentation delay on the same clock, rounds requests to frame boundaries and reports residual timing. [MIDI message summary](https://midi.org/summary-of-midi-1-0-messages) |

The analysis window centre is the midpoint of the half-open sample span. The feature becomes available at its end-exclusive boundary, and a confirmed onset becomes available one sample after its last supporting sample index. A frame's visual control values can only use events available by that frame. That convention establishes causal ordering in the reference. Actual timing also depends on the source, callbacks, processing, delivery and display.

Each invocation of `analyze_reactive` starts a fresh rehearsal trace. A streaming host needs to preserve window, envelope and tempo state across callbacks and reset it after a discontinuity.

## Routing and an example rehearsal

1. **Declare the input.** Identify the microphone, line input or loopback, audio interface revision, input label, zero-based channel, sample rate and clock domain with `InputRoute`. Check the interleaved channel count and select one channel. The route checker surfaces rate mismatches or clock-domain alignment needs before feature extraction.
2. **Choose buffer and window separately.** `Buffer` describes callback size and sample origin. `Analysis` describes FFT window and hop sizes at the same rate. `window_timing` computes how long the window centre waits for the last sample boundary and the next callback. This is separate from the window hop. `reaction_budget` combines non-overlapping stages. Device, compute, control and presentation stages without timings leave the end-to-end budget incomplete.
3. **Map features.** Start with full-scale-normalized RMS for brightness and designated-band power for particle dynamics and geometry. Use an estimated tempo for animation speed and a confirmed onset with hysteresis and cooldown for a scene change candidate. Use `10 log10(power)` for a power feature and `20 log10(amplitude)` for RMS or envelope amplitude. Map a finite input interval to each target's normalized range, with a stated fallback. Above-range values are clipped to the mapping bounds and flagged.
4. **Try the absence and overload cases.** Compare silence, steady noise and a quieter pulse. Observe a rate change with the holdover disabled by expiry. Values at or above numeric full scale are counted. The reference analyzes the supplied values and cannot determine where in a real capture chain analog or digital clipping occurred.
5. **Keep clock and control context.** OSC is represented by a literal address, a timestamp, a clock and a numeric value. `OscControl` checks the address and clock and declares how the value is normalized. `analyze_reactive` applies a freshness limit. An unrelated receiver clock requires an independent time-domain alignment before comparing timestamps. Scene changes and beat presentations are preview candidates for an operator or application.

Example normalized controls from `mappings`:

| Parameter | Input | Mapping |
| --- | --- | --- |
| Brightness | Window RMS amplitude | −48 to −10 dBFS, smoothstep into 0.05–0.90 |
| Particle dynamics | Mid-band power | −55 to −12 dBFS into 0.10–0.90 |
| Geometry | High-band power | −60 to −20 dBFS into 0.15–0.75 |
| Animation speed | Available pulse estimate | 70–175 BPM into 0.15–0.85, with a stable 0.30 fallback |
| Scene gate | Newly confirmed onset | Use a low rearm threshold, a higher trigger threshold and a cooldown. Rehearse competing transients before enabling a host mapping. |

### Host tutorial starting points

- **TouchDesigner.** In an authorized offline rehearsal on the intended build, start with a single selected audio channel and a spectrum-analysis CHOP. Group bins into the declared bands, smooth the values and remap them into a narrow visual parameter range. Compare the synthetic tone's expected frequency with the reported peak before mapping particles. Rehearse silence and low-level input and check the transition to fallback. [Audio Spectrum CHOP documentation](https://docs.derivative.ca/Audio_Spectrum_CHOP)
- **Resolume.** Establish the documented analysis source for the installed edition and build. Try a low-band-controlled brightness parameter first and a separate band for motion. Keep BPM or cue timing in a separate control path so a quiet passage can retain stable pacing. Check the installed edition's parameter smoothing and source choices with cleared synthetic data. [Resolume audio analysis documentation](https://resolume.com/support/en/audio-analysis)
- **Creative coding.** Separate the audio callback from visual drawing. Read the newest eligible snapshot on each draw, map the controls to scene parameters and compare the host analyser's peak and band scale against a known bin-centred tone. Respect a stale beat grid by keeping the stable speed fallback. Use an explicit interpolator and account for its delay if the design needs smoother control. [Web Audio AnalyserNode reference](https://developer.mozilla.org/en-US/docs/Web/API/AnalyserNode)

These recipes are illustrative. `recipe_compatibility` goes through the [versioned software catalogue](software-catalog.md) with the exact release, edition and environment. A compatibility answer requires the catalogue's current evidence review. The synthetic checks exercised no host integration or live equipment.

## Synthetic reference results

| Trial | Result |
| --- | --- |
| Two bin-centred tones at 125 and 1000 Hz, 8 kHz, 1024 samples | Peak error 0 Hz for the dominant 125 Hz bin. Mean-square contributions are 0.18 and 0.03125 respectively. |
| Nominal 15-pulse fixture with a 120 → 150 BPM change | Precision and recall both 1.0 at ±10 ms. Estimated event positions match the fixture sample boundaries. Confirmation took 2.0 ms after the estimated event position. |
| Tempo transition | Both stable rates have 0 BPM error at the probe times. The 150 BPM estimate first becomes available 1.202 s after the change anchor, after three new consistent intervals and confirmation. |
| Quiet and over-full-scale versions | Both match all 15 pulses. Quiet p95 onset position error is 0.125 ms. The high-level fixture reports 1,800 samples at or above full scale. |
| Silence and seeded steady noise | Zero detected onsets and no estimate. |
| Synthetic MIDI Start and 120 BPM Clock | Model schedules the next beat at video frame 59 for a 60 Hz render cadence and 30 ms presentation delay, giving an estimated 13.33 ms presentation error. |
| Sample window latency example | At 48 kHz, a 1024-frame analysis window and a declared 480-frame callback grid contribute 10.67 ms centre-to-end and 8.67 ms callback wait in the selected phase. The illustrative total is 39 ms using 2 ms input, 1 ms compute, 0 ms local delivery and one 60 Hz presentation frame. |

Matching uses the earliest eligible pair within the stated tolerance and consumes each event once. Error statistics report onset location and exclude the later confirmation delay. Precision or recall with an empty denominator is unknown. These measurements describe the synthetic probes and supplied timing model. A real setup needs an authorized loopback or end-to-end marker rehearsal on the actual interface, renderer and display.
