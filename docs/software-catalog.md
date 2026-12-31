# Versioned VJ software catalogue

A software answer applies to a single product, edition, exact vendor release
label, OS release, architecture, deployment and, where specified, host release
and hardware. The catalogue distinguishes official documentation, community
reports and independently executed tests. An exact-scope report alone leaves
compatibility unconfirmed.

See [creative coding and real-time graphics](creative-coding.md) for graphics backend scope, shader validation and reproducible reference scenes.

## Coverage

Run the curated queue offline with Python 3.12.

```sh
PYTHONPATH=src python3.12 -m vjsmag.software_cli coverage
```

The queue covers 23 product or ecosystem entries. Resolume Arena and Avenue,
TouchDesigner and MadMapper have priority one. The Resolume pilot link and
the TouchDesigner and MadMapper leads returned HTTP 403 from the workspace.
The exact seed releases, release dates, capabilities and compatibility
remain unknown. The queue retains their links for primary review.

| Seed | Primary check still needed |
| --- | --- |
| Resolume Arena and Avenue | Resolve the pilot item to an exact release and confirm which edition supports each output route. [Pilot source](https://resolume.com/blog/27125) |
| TouchDesigner | Identify an exact build, tier, operating system, GPU requirements and operator behavior. [Release source](https://derivative.ca/release) |
| MadMapper | Confirm an exact release, its OS requirements and the feature or protocol being claimed. [Vendor source](https://madmapper.com/madmapper/software) |

The remaining queue includes VDMX, Notch, Synesthesia, Modul8, HeavyM,
NestDrop, OBS Studio, Blender, Unreal Engine, Unity, Max/MSP, Processing,
p5.js, openFrameworks, Cinder, Hydra, GLSL, WebGL, WebGPU and custom tools.
Where edition names are not yet inventoried, the queue uses an
`unspecified` slot. Queue entries are source leads. The public example
uses the fictional Prisma product, OS, release notes and workflow.

The software contribution to #5 is a reversible identity and alias model.
Labels preserve original spelling and language and can carry validity dates.
Release records can link opaque story IDs. Product, edition, workflow and
format keys remain separate from editorial tags and story classification.
The live archive reconciliation in #5 remains open.

## Import and compare releases

Use [the JSON Schema](../contracts/software-catalog.schema.json) and the
[synthetic example](../tests/fixtures/software/catalog.json) to prepare a
local catalogue. The import checks field shape, duplicate keys, referenced
editions and releases, dates and exact deployment scope. It records
candidates only. Keep real research and the journal outside Git.

```sh
export PYTHONPATH=src
python3.12 -m vjsmag.software_cli validate tests/fixtures/software/catalog.json
python3.12 -m vjsmag.software_cli diff tests/fixtures/software/catalog.json \
  prisma live 7.9 7.22 tests/fixtures/software/environment.json
```

Each release can list documentation, release notes, learning resources and
related story IDs. Assertions record OS compatibility, hardware, protocols,
input and output formats, licensing, regional prices, dependencies, workflows,
limitations and capabilities. Use a facet and topic per assertion. For
example, `price/us-annual` and `output_format/fixture-cue` are distinct topics.
Record the observation date, the review deadline and a brief original summary.
The URL fields accept HTTPS leads. Put precise heading, page or time locators
in the separately reviewed evidence journal.

A diff is scoped to the same edition and environment. It reports added,
changed and unrecorded assertions. A missing assertion leaves support
unknown. Explicit evidence can document negative compatibility. Semantic
ordering handles `7.9 < 7.22` and numeric prerelease identifiers. Ordering
ignores build metadata, while lookup uses the exact vendor spelling. Vendor
labels outside this grammar can still be looked up by their exact string.

## Get an evidence-grounded answer

A trusted local operator takes the exact `Fact` from `Catalog.facts_for`
and inspects its scope, assertion, basis and review window. They admit its
corresponding `fact.claim()` and evidence through the [decision
journal](evidence-rights-journal.md). A source needs an exact version,
snapshot digest, locator and a reviewer with the evidence role. Only
journal-admitted reproduced-test evidence can establish an independently
executed result. Record the setup and outcome in the local test source.

```python
from datetime import date
from pathlib import Path

from vjsmag.software import Facet, Question, ReleaseKey
from vjsmag.software_import import load_catalog, load_environment

fixtures = Path("tests/fixtures/software")
catalogue = load_catalog(fixtures / "catalog.json")
environment = load_environment(fixtures / "environment.json")
scope = Question(ReleaseKey("prisma", "live", "7.9"), environment, Facet.WORKFLOW, "dual-output")
as_of = date(2026, 3, 10)
print(catalogue.answer(scope, on=as_of).reason)  # review_journal_required
```

Pass the host's authenticated `DecisionJournal` as `journal=` to assess the
candidate. Use `release_answers("prisma", "live", environment, Facet.WORKFLOW,
"dual-output", on=as_of, journal=journal)` to check the known releases of
one edition. Each result includes its own exact scope. The requested date
filters the candidate window. Journal checks always use the current trusted
review state.

Current conflicting manuals or disagreement with a reproduced test cause
abstention. Reports remain separately attributed. An expired review, missing
primary source, revoked citation, mismatched claim revision or unrecorded
environment leaves the answer without a compatibility verdict. The output
references journal citations with exact locators and includes no source
passages. The caller must apply its access and rights policy before sharing
local results.

For a stored answer, call `catalogue.is_current(saved, on=as_of,
journal=journal)` before reuse. An answer for a different release or
environment needs its own assessment. A host can also track accepted
`Answer.receipts` using the journal's artifact invalidation API. This catches
revoked sources, superseded claims and changed review evidence. The
catalogue's reuse check also catches the expiry of a candidate review window.

## Verification

Run the repository's locked offline checks. The catalogue suite covers
semantic precedence, exact release identities, renamed and reused editions,
standalone and plugin separation, conflicting manuals, stale instructions,
removed OS support, missing primary evidence, forged approval fields and
withdrawn sources. It uses synthetic sources and does not execute vendor
software.

```sh
PYTHONPATH=src python3.12 -m pytest -q tests/test_software_catalog.py
```
