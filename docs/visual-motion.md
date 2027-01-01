# Local motion and temporal review

The workstation motion command measures anonymous screen-space trajectories and timing in cleared VJ clips, filmmaking samples and motion graphics. It produces a private report for human review.

## Native setup

Use Python 3.12 and the VJs Mag wheel in a separate operator-approved environment. Stage FFmpeg, FFprobe, bubblewrap and prlimit from the workstation's approved system packages. The decoder uses `/usr/bin/ffmpeg`, `/usr/bin/ffprobe`, `/usr/bin/prlimit` and an available bubblewrap. Stage eligible Python wheels in a private wheelhouse and install the pinned optional dependencies offline:

```sh
uv pip install --offline --no-index --find-links "$approved_wheelhouse" \
  --require-hashes --only-binary :all: -r packaging/motion/requirements.txt \
  --python "$motion_python"
```

The optional lock does not change the core project's dependency lock. OpenCV uses CPU flow with one thread and OpenCL disabled. The private decoder requires Linux namespace isolation. It exposes no network and reads media from stdin with the pipe protocol and a restricted demuxer list. If isolation is unavailable, the command returns `motion_namespace_unavailable` and withholds output. Production decode has no direct-process fallback.

## Analyze an approved clip

Admit a source revision for the exact media bytes and an eligible footage, artwork, recording or derivative component through the journal. Grant `view`, `decode` and `analyze` on platform `motion-review` for the workstation's purpose, territory and article scope. Link soundtrack and other rights components when applicable. An authorized motion analysis does not grant permission to reproduce or export the material.

Create a private JSON request with `source` and `component` objects containing `namespace`, `identifier` and `revision`. Include `snapshot_sha256`, an absolute local `path`, and the boolean `audio`. The file and its containing directory must be owner-only and outside Git.

```sh
"$motion_python" -m vjsmag.workstation --root "$state" motion \
  --request "$private/motion-request.json" --output "$private/motion-review.json"
```

Use a short clip with one usable video stream and, for audiovisual comparison, at most one audio stream. The reader accepts Matroska, WebM, NUT and streamable ISO base media inputs using the reviewed codec list in `motion_media.py`. It bounds the source to 48 MiB, at most 240 presentation frames within 12 seconds, separations of at least 1/240 second, and at most a 4096 × 2160 source pixel count. Analysis rasters are grayscale, unrotated, at most 320 pixels on the longest edge, with their original dimensions reported. Unsupported timelines, changed frame geometry and unmatched sample counts return a failure. The command keeps exact native PTS and time bases and checks the frame inventory against the decoded raster count. Larger sources require a separately cleared exact clip revision.

With `audio: true`, the tool uses the native 8–48 kHz rate and a checked S16 mono downmix from one- or two-channel audio. It preserves the first audio PTS and verifies sample continuity and count. Raw rasters and PCM remain in transient processing. The private result contains source and component pins, trajectories, measures and candidate event times. CLI logs contain only status and counts. Evidence and rights are checked before intake, after decoding, and immediately before the private write.

For dedicated onset correlation, drift, beat alignment and a reviewed timing target, use the same command with `--sync-only`. The output keeps original frame PTS and audio sample references. [Audiovisual synchronization workflow](av-synchronization.md)

## Read the measurements

| Analysis | What to verify |
| --- | --- |
| Optical flow and motion intensity | Farneback flow estimates movement within textured neighborhoods. Percentile speeds use actual frame spacing and are expressed in processed pixels per second. Inspect occlusions, flat regions and rapid sampling changes before interpreting a direction or speed. |
| Trajectories and acceleration | Pyramidal Lucas–Kanade tracks anonymous image features with forward and backward checks. Per-pair acceleration uses the two interval velocities and the interval between their midpoints. Trajectories never bridge a detected interruption or sample gap. |
| Camera and layer candidates | Broad, supported translation or similarity fits describe coherent screen movement. Residual motion can indicate multiple layers, deformation or a possible morph. Review the shot or edit composition to distinguish camera action from movement of the depicted content. |
| Transitions and animation holds | Adjacent luminance and histogram changes flag abrupt transitions. A one-frame departure followed by a near-return flags a flash candidate. Sustained monotonic brightness changes flag a gradual transition candidate. Near-identical sampled pairs support a hold interval through the last matching PTS. |
| Looping and visual rhythm | Regular continuous samples can establish an appearance recurrence at a nonzero lag. Rhythmic cues use repeated events or motion-intensity peaks. The tool abstains from lag-based recurrence when timestamps are irregular or the clip is interrupted. |
| Audiovisual synchronization | Pair visual transitions and broadband audio onsets only when a nearby one-to-one pairing is unambiguous. Report audio-minus-picture candidate offset, spread and a sampling interval bound. Confirm that the anchors describe the same event before diagnosing sync or clock drift. |

The editorial notes are explicitly possible readings of the motion evidence. An editor can consider how a repeated motif structures a VJ passage, how acceleration punctuates a reveal, or how coherent screen motion guides attention. Approval of those readings requires reviewing the source and performance context.

## Reproduce the synthetic evaluation

```sh
PYTHONHASHSEED=0 TZ=UTC "$motion_python" -m vjsmag.motion_benchmark
```

Optional `--fixtures "$private/fixtures"` writes the nine generated NUT clips to a fresh owner-only directory outside Git. Their inputs are programmatic textures, translations, zoom, fade, holds and audio test pulses. This benchmark runs real FFmpeg and OpenCV on its internally generated inputs. The workstation command keeps isolation mandatory for media supplied by an operator.

The synthetic run preserved all reference PTS and decoded grayscale rasters. The fixed-translation fixture had 0.0863 processed-pixel p95 trajectory error. The cut-and-flash fixture detected all five candidate events without false positives, and the continuous fade matched its expected interval. The test loop recurred at 16 frames, and the synthetic audio onsets recovered the inserted 50 ms offset. The scorecard records each fixture's generated media digest. Private media decoding and independent editorial review were **NOT EXECUTED**. [Synthetic scorecard](visual-motion-results.json)
