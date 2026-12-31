# VJ performance rehearsal

The rehearsal simulator reads an authored show and a synthetic event timeline.
It produces recommendations and a trace of virtual layer state. It has no
output connection to a show, application, controller or device.

## Performance contracts

A show records a stable ID, show-file revision, application product,
edition, release, OS profile and any host build. Its decks hold logical
clip layers with order, opacity, blend modes and optional effects. Clips
declare their source, layer, visual function and the author's intended
intensity. Controller bindings use distinct MIDI note or CC keys and OSC
addresses. Duplicate mappings make a controller request ambiguous.

| Concept | How the rehearsal evaluates it |
| --- | --- |
| Visual decks, layers and show files | The cue must resolve to a declared clip on a known layer in the exact show profile. |
| BPM and beat grids | Exact rational BPM drives virtual beat phase. A tempo change preserves the current phase. A clock report without an anchor leaves quantized cues on hold. |
| Cueing and transitions | Immediate, beat and bar cues follow their explicit timing. A cue can miss its intended beat even when it lands on the grid. A second cue cannot interrupt an unfinished layer transition. |
| Live improvisation | An improvised cue has its own intent and needs an authored opening for improvisation. A guest handoff also needs evidence for the handoff workflow. |
| Audiovisual dramaturgy and pacing | Authored openings, builds, releases and codas define timing, intensity and cue spacing for this show. These values express the author's plan. |
| Visual composition and effects | Additive layers use a bounded composition budget before a virtual cue. The budget is a rehearsal heuristic. A feedback loop with an absent or unbounded gain stays on hold. |
| Performance recovery | An interruption holds the affected virtual layer and can propose previewing a designated fallback. Only a separate synthetic fallback request can change the virtual state. |

Recommendations include a check, a rollback, and an uncertainty statement.
A reschedule is a proposed time in the rehearsal copy. A returned source
remains in preview until a new explicit cue. A clock or feed observation at
the same timestamp is evaluated before a cue. Conflicting simultaneous
observations are rejected. During a crossfade, loss of either endpoint
holds that layer.

## Versioned workflow evidence

The public teaching profiles are synthetic. Each uses the exact fixture
version `1.0.0-synthetic`, its own edition and environment, and cited
fixture locators. The profiles exercise deliberately different
performing models.

| Teaching profile | Fixture workflow and boundaries |
| --- | --- |
| Resolume | A deck-and-layer model with a guest crossfade on an authored downbeat. [Vendor lead](https://resolume.com/software/release-notes) |
| VDMX | Independent routing and an immediate house-layer trigger. Evidence for a separate phase provider remains open. [Vendor lead](https://vidvox.net/) |
| TouchDesigner | A copied operator graph with a dedicated feedback layer and a bounded loop. [Vendor lead](https://derivative.ca/release) |
| Notch | A hosted block with a pinned synthetic host build. The fixture excludes direct OSC control for that block. [Vendor lead](https://manual.notch.one/1.0/en/docs/) |
| Custom creative code | A patch event loop with an authored OSC address, clock assumptions and composition limits. |

The vendor source requests were blocked by the workspace with HTTP 403.
The lead links are review targets. No real product build, menu, controller
binding or feature entitlement was verified here.

For production records held privately, `CatalogueEvidence` reads the existing
[software catalogue](software-catalog.md) with its exact `ReleaseKey`,
`Environment`, and decision journal. Register a `workflow` fact with the
workflow prefix and feature topic. For example, a cue fact for the operator
graph profile uses `operator-graph-cueing`. Each source needs its exact
release and locator. Declaring a beat grid does not establish support for
bar-quantized cueing, and transition support alone does not establish a
crossfade. The trusted caller supplies the current source
permission check for every citation. Lack of access, reports without primary
support, expired evidence, conflicting evidence and an edition or host-build
mismatch hold the cue. A documented exclusion is reported explicitly.

A citation from an independently executed source is labeled separately
from documentation and synthetic evidence. The simulator still reports a
simulation when it uses that citation. Keep private cue sheets, sources,
review credentials and source access decisions outside Git.

## Run and interpret the fixtures

```sh
export PYTHONPATH=src
python3.12 -m vjsmag.performance_fixtures profiles
python3.12 -m vjsmag.performance_fixtures scenario tempo-change-moves-grid
python3.12 -m vjsmag.performance_fixtures scenario emergency-fallback
python3.12 -m vjsmag.performance_fixtures evaluate
python3.12 -m pytest -q tests/test_performance_rehearsal.py
```

All 36 synthetic scenarios matched their expected reasons, virtual actions,
final layer states and proposed times. The evaluator recorded zero
unexpected virtual actions and zero operator tests. In the tempo-change
fixture, the virtual clock moves from 120 to 90 BPM after beat two. The
request at two seconds is held at beat 3½ and the next predicted timing is
`7/3` seconds. In the phase-drift fixture, the downbeat suggestion changes
by `1/200` of a second. The missing-feed fixtures show both a held preview
and an explicitly simulated fallback. The report serializes exact rational
values as strings and includes the planned and observed release profiles.
