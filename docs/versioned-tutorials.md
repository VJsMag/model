# Versioned tutorials and rehearsal checks

The tutorial library keeps an exact software and hardware setup with each
procedure. A record specifies the audience, skill level, OS and application
build, hardware revision, firmware, signal diagram, prerequisites, setup
steps, observable checkpoints, failure symptoms and recovery. Software pins
reuse the catalogue's exact release and environment types. The signal diagram
identifies the intended video, control or timecode leg. A diagram does not
establish hardware compatibility.

## Create and review a candidate

The [tutorial schema](../contracts/tutorial.schema.json) describes the local
candidate contract. The [NDI example](../tests/fixtures/tutorials/ndi-handoff.json)
uses a fictional application, hardware, and both a versioned source and an
exact locator. Candidate JSON has no execution or approval field.

```python
from pathlib import Path
from vjsmag.tutorial_io import load_tutorial
from vjsmag.tutorial_review import TutorialLibrary, render_private

tutorial = load_tutorial(Path("tests/fixtures/tutorials/ndi-handoff.json"))
library = TutorialLibrary((tutorial,))
claim = library.claim(tutorial)
```

A trusted local operator reviews the full candidate and admits the exact
claim and located evidence via the [decision journal](evidence-rights-journal.md).
Every source pin records its source revision, snapshot digest and locator.
The journal checks the record and access to each cited source in the same
snapshot. The application supplies an authenticated `EditorialContext`
with a current rig inventory, locally checked resource observations, and
source-bound `Use.VIEW` requests for `private-editorial` and
`tutorial-review`. The tutorial library never probes source URLs.

Use `render_private(library.review(tutorial.id, tutorial.revision, context))`
for a source-cited plain-text packet. The context is supplied by the local
host. Keep rendered packets, review identities, actual operator records and
private source locators outside Git. When review or viewing rights are
unavailable, the packet shows status and omits the procedure.

## Current instructions and historical access

Documentation review and test execution are separate.

| Status | Meaning |
| --- | --- |
| Documented | An exact procedure has reviewed, currently viewable source evidence. |
| NOT EXECUTED | There is no eligible operator test record. A passing simulation leaves this status unchanged. |
| Operator passed or failed | A reviewed reproduced-test record provides scoped observations from an authenticated operator distinct from the documentation verifier. The evaluator checks the submitted observations. |
| Current for exact rig | The head revision has current documentation, an unexpired passing operator test, a matching rig and fresh resource checks. |

The trusted host supplies operator identities and privately holds each
`OperatorRun` with its exact tutorial and rig fingerprints, performed date,
located test-log source and observations. A human reviewer must verify the
record describes an actual run before admitting `run.claim()` against a
reproduced-test source. Successful simulations have no path to admit an
operator run. A failed eligible run takes precedence over a same-day pass.

The default review windows are 90 days for fast-moving material and 180
days otherwise. The review deadline applies at the start of its date.
Software release, OS profile, hardware revision or firmware drift blocks
current lookup. Changed source revisions or digests, broken or offline
references, expired resource checks, withdrawn evidence and expired rights
also block current lookup. Resource checks are supplied to each review by
the local application. They are never fabricated from published URLs.

`library.current(id, context, runs=reviewed_runs)` looks only at the head
revision. It never falls back to older instructions. Use
`library.revisions_for(id, historical_rig)` and
`library.review(id, revision, context)` to select historical instructions
explicitly. Earlier revisions keep their own evidence bindings and remain
readable while that evidence and its viewing rights remain valid. A revised
or withdrawn source can leave a historical packet with status alone.
Neither the private eligibility result nor a successful real test is
publication clearance.

## Rehearse offline

```sh
export PYTHONPATH=src
python3.12 -m vjsmag.tutorial_fixtures render ndi
python3.12 -m vjsmag.tutorial_fixtures evaluate
python3.12 -m pytest -q tests/test_tutorials.py
```

The example renderer covers NDI guest handoff, media server playback,
projection mapping alignment, frame-rate troubleshooting and controller
synchronization. Each packet is labeled synthetic and **NOT EXECUTED**.

The [synthetic case schema](../contracts/rehearsal-case.schema.json)
accepts exact tutorial revisions, typed observations and an expected
decision trace. The evaluator compares observations only. It never opens a
device, applies a setting, runs a shell command, or changes the application.
For rate checks, a rational such as `60000/1001` is compared exactly.
The slate counter check uses an increasing sequence of synthetic samples.
An unavailable checkpoint enters the hold-and-escalate recovery.
A rollback reports recovery only after its own observation is confirmed.

The fixture scorecard checks expected branch choices, checkpoint order and
recovery. Its 24 cases include a missing NDI source, a frozen slate, a
failed rollback, a 30 versus 60 rate discrepancy, and 59.94 versus 60.
The tutorial tests also exercise offline documentation, expired
verification, a withdrawn source, forged status fields, mismatched versions
and retained historical revisions. No real equipment or vendor-specific
workflow was tested.
