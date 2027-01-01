# Local media understanding

The media library builds private metadata, timed speech and caption drafts,
sampled visual observations, scene intervals, chapter candidates, and
timecoded search results. The catalogue distinguishes VJs Mag editorial
recordings, VJs TV performances, third-party material, private rehearsals,
and licensed recordings. Hosting and intended use are separate fields.

## Rights and local intake

The authenticated local host registers an `Asset`, an optional `Intake`
attachment and a `Scope`. Catalogue lookup needs view permission. It reads
neither paths nor URLs. External links remain links, and private rehearsal
entries stay metadata-only. An independently cleared third-party local copy
must be registered as a separate pinned attachment. The pipeline has no
downloader.

Attachments must be regular files in an owner-only directory outside Git.
Input is bounded to 64 MiB and 120 seconds. Symlinks, traversal, hardlinks
and digest changes fail closed. The rights journal checks the active
source, SHA-256, media component and current grants together. Component
rights apply to the entire registered tree. Register any artwork, footage,
music, soundtrack and caption components for their respective holders.
Public accessibility alone grants no permission.

| Operation | Required uses |
| --- | --- |
| Catalogue reference | View |
| Probe or decode local bytes | View and decode |
| Speech transcription | The above and transcribe |
| Frame sampling and local visual analysis | View, decode and analyze |
| Timecoded index and lookup | Prior processing uses and index |
| Read an excerpt in search results | Prior processing uses, index and quote |
| Generate a private WebVTT draft | Prior processing uses, index, quote and export |

Processing checks permission before input access, before each adapter and
before returning or indexing results. Search returns coordinates without
excerpts when quote permission is unavailable. The in-memory index is
partitioned by exact scope. `reconcile()` deletes entries whose current
grants or source revision fail. Search and export reconcile before returning
data. Rebuild the index when the process restarts. Already delivered local
drafts are outside the in-memory cache and should be governed by the host's
withdrawal procedure. There is no publication or media export path.

## Adapters and provenance

- `FFmpeg` probes and decodes bytes in an isolated Linux process. The
  decoder accepts a bounded container allowlist and the pipe protocol.
  Namespace isolation, empty credentials, limited mounts, a timeout and
  process/file limits apply. Private decoding fails closed when isolation
  is unavailable. The current adapter rejects discontinuous audio and
  unsupported timestamps.
- `WhisperCompatible` takes segment JSON from a local worker shim. The
  operator must approve the exact worker and weight hashes and verify the
  license. The worker receives mono PCM and returns times in seconds
  relative to its first sample. Times map to the nearest native sample
  before validation. A worker requiring 16 kHz must handle or reject other
  sample rates explicitly and keep its time offsets relative to the input.
- `ApprovedVision` takes candidate observations from a local reviewed
  worker. The request supplies a bounded RGB sample and its dimensions.
  Output accepts a narrow vocabulary of visible technical labels,
  bounded OCR candidates and separately labeled hypotheses. There is
  no face identification. Hypotheses are excluded from timecoded search.
  Frame coordinates and scene candidates are available without a vision model.

The model shim runs inside the same network-isolated process envelope.
It reads a JSON request from stdin and writes one bounded JSON object to
stdout. The worker and weight file are read-only mounts from an owner-only
directory. The configured shim and weights are version pinned and no
provider is selected automatically.

`whisper_transcribe` replies with `segments`, each containing `start`,
`end`, `text` and an optional anonymous integer `speaker_cluster`.
`technical_vision` replies with `observations`, each containing `kind`,
`label` and a sample-pixel rectangle `[x, y, width, height]`. Unknown
fields are rejected. Raw frames and PCM stay in memory, and neither
adapter can approve its own evidence or rights.

The timeline keeps native time bases, original PTS and frame ordinals,
with rational timestamps relative to the recorded origin. Audio cues
retain sample positions when they fall within the decoded PCM range.
A missing audio stream or near-zero PCM produces silence cues with no
ASR call. Returned speech in an inaudible sample range is discarded.
Other unresolved sound is labeled non-speech or unresolved. Speaker
clusters remain unverified and carry no identity inference.

Scene boundaries reflect changes between sampled frames and are candidates.
Visual observations cite the actual sample position, image checksum and
pixel coordinates. Chapter candidates list supporting cue IDs. ASR text
stays immutable. A human-reviewed correction binds the exact asset, cue,
replacement text, times and glossary changes. Successive corrections are
journal revisions. Withdrawn correction evidence removes the edited text
from search and draft output. The original cue remains available only
while its media rights are current.

WebVTT is labeled as a local draft and ordering is checked after conversion
to milliseconds. Accessibility and editorial review still apply before
any use. The workspace could not fetch the [W3C accessibility resource](https://www.w3.org/WAI/media/av/)
because the connection returned HTTP 403.

## Reproduce the synthetic run

```sh
export PYTHONPATH=src
python3.12 -m vjsmag.media_fixtures evaluate text --memory
python3.12 -m vjsmag.media_fixtures evaluate multimodal --memory
python3.12 -m pytest -q tests/test_local_media.py

fixture_dir=$(mktemp -d)
python3.12 -m vjsmag.media_fixtures generate "$fixture_dir"
```

The generated FFV1 clips use original colored slates and an original
synthetic spoken phrase. A silent PCM clip and a separate clip without an
audio stream exercise both negative checks. FFmpeg 7.1.5 produced
byte-identical clips on repeated builds in this workspace. The fixture-only
FFmpeg smoke observed video PTS `0`, `1000` and `2000` at a `1/1000`
timebase. It verified 48,000 mono PCM samples at 16 kHz in each audio clip,
all zeros in the silent clip, and no audio stream in the video-only clip.

The production adapter's Bubblewrap probe failed in this workspace because
the user namespace could not initialize. The FFmpeg smoke ran the same
probe and decode arguments only on the newly generated fixtures. It did
not relax the production isolation check. No real Whisper or vision model
was measured. There were no approved local weights for the task.

| Synthetic result | Text-only mock | Multimodal mock |
| --- | ---: | ---: |
| Raw WER | 100% (4 edits on 4 reference words) | 100% |
| Technical term recall | 1/3 | 1/3 |
| Mean caption boundary error | 45 ms | 45 ms |
| Mean chapter boundary error | 520 ms | 0 ms |
| Accurate observed citations | 1/1 | 2/2 |
| Judged citation coverage | 1/2 | 2/2 |
| Unsupported visual candidates | 0, no frames sampled | 0 across three sampled frames |
| Invalid captions / silent speech cues | 0 / 0 | 0 / 0 |
| Approximate process peak RSS | 15.8 MiB | 15.9 MiB |

The fixture ASR intentionally misspells two VJ terms. The metrics test
detection, timing and scoring logic on one small designed clip. Process
RSS includes Python and SQLite and does not measure model memory. The silent
fixture has no reference words, so its WER is unavailable. Boundary errors
pair ordered reference and observed fixture boundaries, with missing and
extra boundaries counted separately. Citation accuracy checks the pinned
source, stream, exact frame when applicable and containment of the judged
time. These results establish fixture behavior only.
