# Filmmaking and audiovisual post-production

Issue [#46](https://github.com/VJsMag/model/issues/46) covers planning from a camera setup through editing, finishing and cinema-to-live-show handoff. The module operates on written briefs, declared formats, scalar measurements and sequence inventories. Its public fixtures are entirely synthetic. Creative decisions, derived measurements and reviewed product or standards claims use separate records.

## Reproduce the synthetic work

Use the repository's [locked offline setup](../README.md#offline-development).

```sh
python -m vjsmag.film_fixtures craft
python -m vjsmag.film_fixtures briefs
python -m vjsmag.film_fixtures cases
python -m vjsmag.film_fixtures evaluate
python -m pytest -q tests/test_film.py
```

The brief command gives three written briefs with their destination contracts. The scenarios cover capture geometry and exposure, frame-rate conform, timecode, image plates, alpha and colour, storage, audio sync and live playback. Each scenario compares a computed result with a fixed analytical expectation. An independent label enumeration in the tests checks the first 20 minutes of both supported drop-frame rates. The evaluation is intended for technical review and does not record human editorial approval.

## Plan the picture and the edit

Describe the intended effect with `ArtNote`, the framing and coverage with `ShotPlan`, and the edit or finishing deliverables with `PostStep`. A `ProductionBrief` keeps these choices attached to revisioned destination requirements. Use `film_craft.PRACTICES` for the technique and rehearsal taxonomy.

| Area | Artistic decision | Technical check |
| --- | --- | --- |
| Cinematography and framing | Decide where attention should sit and how far the viewer should feel from the subject. | Confirm active sensor dimensions, working distance, raster aspect and the safe region for each destination. |
| Lens and exposure | Choose perspective with camera position, framing with focal length and the desired blur with exposure time. | Measure crop and focus behavior if they matter. Check flicker, lighting variation and clipping on a cleared test. |
| Lighting and movement | Decide which surfaces to separate and what a move should reveal. | Record isolated key and fill readings on the same measurement plane, and define camera movement endpoints relative to repeatable cues. |
| Editing and montage | Use screen direction and match action where spatial continuity serves the scene. Deliberate discontinuity can set the montage rhythm. | Check declared action axis and screen direction with `check_cut`. Retain source IDs, timebases and handle counts. |
| Chroma keying and compositing | Choose which edge detail and translucent material should survive the composite. | Compare the matte over known backgrounds and record colour transforms, straight or premultiplied alpha, image numbering and handles. |
| VFX and motion graphics | Set the level of integration, legibility, transitions and duration. | Check returned sequence completeness, colour tags, aspect, frame count and audio sync before conform. |
| Cinema to live show | Decide cue entry, loop exits and alternate visuals before venue rehearsal. | Compare the actual deliverable metadata to the target, then measure media read and decoder performance on the exact player. |

`lens_framing` uses a rectilinear pinhole approximation. For a focal length `f` and active width `w`, horizontal field of view is `2 × atan(w/(2f))` with nominal horizontal desqueeze applied. Multiply the width-to-focal ratio by the working distance for estimated plane coverage. A 36 mm active width with a 50 mm lens at 5 m gives a nominal width of 3.6 m. Optical distortion and focus breathing affect real setups.

`shutter_seconds` returns `shutter_angle_degrees / (360 × fps)`. At 180° and 24000/1001 fps, the result is 1001/48000 seconds. `exposure_change` compares shutter time, aperture area and ND at fixed scene luminance. It reports ISO setting separately. Dropping sensor exposure by one stop and raising ISO by one stop are two actions with distinct effects. `light_balance` reports both `key/fill` and `(key+fill)/fill` from isolated lux readings. It assumes additive readings on the same plane.

## Timing, formats and handoff

| API | Contract |
| --- | --- |
| `film_timing.frame_count`, `seconds_for_frames` | Use exact fractions such as `Fraction(24000, 1001)`. The caller states whether a fractional frame must be rejected, covered, floored or rounded to nearest with ties up. Frame spans are half-open. |
| `film_timing.TimecodeRate`, `TimecodeStart` | Convert between a whole-frame index and a position label within an explicit 24-hour cycle. Drop-frame labels use a semicolon. At 30000/1001 and 60000/1001, skip two or four label numbers respectively in each minute other than every tenth. No picture frames are removed. A cycle rollover must be supplied explicitly. |
| `film_timing.conform_frames` | Choose duration preservation with frame rounding or reinterpret a fixed count at a new rate. Report any changed duration and flag when the audio plan needs revision. Interpolation and retiming quality need separate validation. |
| `film_formats.VideoFormat`, `AudioFormat`, `CaptureFormat` | Declare container, raster and pixel aspect, cadence and rate, scan and field order, codec/profile/level/coding structure, chroma and sample depth, colour tags and alpha. Keep audio track presence, PCM sample depth and channel order explicit. A nominal VFR value cannot determine an exact frame count or duration. |
| `film_formats.ImageSequence`, `Handoff`, `Delivery` | Reconcile the supplied image inventory against the declared frame range. Report gaps, duplicates, out-of-range numbers and total bytes only when completeness and sizes are known. Compare exact format, audio, alpha, image type, timecode mode and program duration in frames where required. Handles are excluded from the program frame count. A match describes the supplied metadata. |

The non-drop 23.976 label `01:00:00:00` maps to frame 86,400, or 3,603.6 elapsed seconds from zero. The 29.97 drop-frame label for frame 1,800 is `00:01:00;02`. Keep the label, rational frame rate and clock reference together. Variable-rate material needs timestamps or a measured conform. A timecode label alone cannot establish that two devices share an epoch or are synchronized.

### Bitrate, storage and troubleshooting

- `active_picture_rate` uses pixels × frames/s × bits/component × average samples/pixel. RGB and 4:4:4 use 3, 4:2:2 uses 2, and 4:2:0 uses 1.5. When explicitly declared, full-resolution alpha adds one sample per pixel at the same depth. Exclude blanking, audio, packet overhead and compression from this active-payload figure. A 3840 × 2160 progressive 24 fps 10-bit 4:2:2 picture without alpha is 3,981,312,000 bit/s.
- `packed_pcm_rate` uses samples/s × channels × bits/sample. Packed 48 kHz, stereo, 24-bit PCM is 2,304,000 bit/s. Container padding and larger storage-word sizes need separate accounting.
- `average_file_rate` divides a supplied whole-file byte count × 8 by the elapsed seconds. It gives a muxed average and leaves the peak unknown.
- `storage_plan` divides the sum of stream average bit/s × elapsed seconds by 8, applies the stated mux overhead, adds fixed bytes and rounds up for one copy before multiplying by copies. A muxed whole-file rate already includes its overhead. Missing averages produce a known subtotal and an unknown total. Peak demand is a separate playback input. Decimal GB uses 10⁹ bytes and GiB uses 2³⁰ bytes. The two-copy fixture uses 120 s, a 100 Mbit/s video average, the stated PCM rate, 1% overhead and 400 fixed bytes per copy. It totals 3,099,812,000 bytes. `image_storage` accepts a supplied whole-image byte average. For complete image inventories, sum the observed byte sizes instead.
- `sync_estimate` compares corresponding picture and audio anchors on a declared common epoch. Positive audio-minus-picture means audio is later. It reports the first and final offsets, their change, and the change divided by the picture span in parts per million. Use more than two anchors to spot deviations from linear drift. In the synthetic drift case, a 60 ms change over 600 s gives +100 ppm. Clock, device processing and event-pick uncertainty require separate measurements.
- `playback_estimate` compares declared media demand with sustained read rate and decoder p95 against the frame interval. It compares bursts only over matching observation windows. Dropped frames establish degraded behavior for the supplied observation. Shortfalls help prioritize experiments, such as comparing an easier-to-decode proxy with storage and output conditions held fixed. Decoding consumes only part of the end-to-end frame interval, and neither a file extension nor a metadata match establishes playback capacity.

## Evidence and rights boundary

For an actual camera, software version or delivery standard, use `Specification` with the exact subject, firmware/release/edition, configuration, review window and one atomic statement. Its scope token binds the journal to that exact subject and configuration. Use the same token for the source revision's `product_version`. Register the source snapshot and its precise locator with the [local evidence journal](evidence-rights-journal.md). A user-authorized human reviewer checks that the manual, release note or standard supports the statement at that scope.

`reviewed_specification` requires a current review and a host-provided authorization check for the current source revision. Camera and software claims require official documentation or manufacturer authority. A delivery standard statement requires a reviewed standard citation. Contradictions, stale reviews, unapproved source access and withdrawn sources yield an unknown answer. The current module contains no real product or standards claims. Its tests exercise the evidence path with fictional manuals.

Keep real media, reference snapshots and journals in authorized local storage outside Git. Actual media analysis or processing belongs in a separate rights-gated workflow that checks the current asset and its components for the intended purpose. These APIs provide metadata math, checks and planning language. The synthetic review contains no footage analysis or publication action.
