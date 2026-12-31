# AV technician field operations

Issue #52 adds private planning records and a deterministic, offline incident simulator. The public rider, equipment, readings and show names are fictional. The workflow reuses the [directed signal graph](signal-engineering.md) from #20. Issue #22 tracks versioned technical tutorials and #28 tracks diagram and rehearsal evaluation. This module can run on its own.

## Build the paperwork

Create an `OperationsPlan` and capture it with `Baseline.capture(plan, graph)`. The baseline binds the rider and operational revision to the graph's exact port and hop declarations and the plan's device firmware and software builds. A change to the patch, mode, firmware, cue sheet or other plan content changes the digest. The local host supplies the saved baseline, current graph and observed builds for each report.

| Record | Use |
| --- | --- |
| Rider | Record venue requirements, accessibility services and available changeover time. Identify who owns each service when handing off. |
| Patch list and I/O schedule | List directed graph hops, monitored signal paths, channel labels, output bus, source and destination, active intervals, operator and required services. Give audio, video, control and sync their own logical routes. |
| Cue sheet | Record the show-relative millisecond, phase, assigned owner, verbal call, checkpoint and hold trigger. A cue must fall inside the scheduled I/O intervals. |
| Workflow tasks | Follow load-in, signal checks, rehearsal, show monitoring, changeover and handoff. Keep the prior tasks, next observable checkpoint and stop condition with each task. Put an explicit specialist referral on work that needs it. |
| Monitoring and redundancy | Identify the source, assigned standby return, check location, owner, required services, allowed observation age and each path's failure domains. Record shared dependencies, including a common receiver or display path. |
| Power inventory | Record equipment nameplate watts and exact source references. The handoff includes a known subtotal, unknown equipment and a complete inventory total only when every entry is accounted for. |

Power inventory totals are label-based planning data for a licensed electrical professional. Circuit sizing, distribution, energization and fault investigation are referred to that professional under venue procedures. Structural movement goes to a qualified structural engineer, rigging movement to a qualified rigger, and laser boundary concerns to a qualified laser safety professional. A report of any of these hazards immediately holds the cue and identifies who must take over. The workflow issues no safety certification.

## Record and diagnose an incident

Record the incident's phase, affected patch, baseline digest, opening time, diagnostic deadline and reported hazards. Supply observations with their route, time, provenance and local reference. Counter readings use deltas or utilization from an explicit window. Refresh is an exact rational in hertz. Times are integer milliseconds relative to a single show clock. Keep photographs, inventories, observation logs and real operator IDs in private storage.

`diagnose` returns the retained observations, separate evidence-linked hypotheses, prioritized diagnostic steps with observable checkpoints, a fallback, and a stop condition. Missing observations leave causes unresolved. Conflicting readings, wrong routes, stale baseline data and reported hazards hold the affected work. The workflow uses read-only diagnostics and returns advice to the show caller. It contains no connection to show controls or equipment.

| Reported incident | First distinctions to check |
| --- | --- |
| Missing NDI feed | Sender preview, publication state and receiver discovery are distinct. A blank receiver leaves the cause unresolved. |
| Incorrect refresh | Compare the exact source and sink refresh against their scheduled modes. For example, 60000/1001 Hz and 60 Hz are distinct. Playback frame rate is separate. |
| Intermittent HDMI | Compare local preview, sink lock history and link error deltas for the reported interval. Record a link or negotiation hypothesis when the observations warrant it. |
| Network loss | Compare receiver loss, directional egress queue drops and utilization from the same observation window. The fixture's 900-permille cue prompts investigation. Use same-window drops and loss to support a congestion hypothesis. |
| Incorrect media-server routing | Trace the composition in preview through the assigned bus to the intended confidence return. |
| Failed redundancy | Check active schedule, accessibility coverage, shared failure domains and fresh readings from every required independent standby monitor. |

A hold and notification are available for every incident. A standby can be proposed for **off-air review** only when both paths are scheduled, their output formats and access-service requirements agree, the declared dependencies are separate, and all standby checks are current. The show caller owns any transition. Use `prepare_handoff` to carry the incident ID, bound baseline, transfer roles and remaining stop condition to the receiving operator.

## Record a fix separately

`FixAttempt` describes a change that was already performed under the relevant local procedure. A qualifying retest includes a failing before observation, working return observations that span the agreed interval, no subsequent failing return, and a symptom-specific checkpoint. Set the interval and test context to cover the actual failure pattern and representative load. The five-second lower bound only prevents instant fixture confirmations.

`simulate` can produce `simulated_recovery` from synthetic observations. For private operator logs, `attest_fix` recomputes the retest and requires the authenticated operator on a trusted local roster. The host authenticates the observer and origin separately from the input JSON and stores the attestation in its private incident log. It invokes the attestation explicitly with verified operator observations. An operator-verified fix is limited to the recorded retest under its stated conditions.

## Reproduce the evaluation

```bash
uv run --no-sync python -m vjsmag.av_operations_fixtures plan
uv run --no-sync python -m vjsmag.av_operations_fixtures evaluate
uv run --no-sync python -m pytest -q tests/test_av_operations.py tests/test_signals.py
```

The evaluator exits with an error if any expected outcome differs. It checks 39 incidents and recovery scenarios, including missing feeds, refresh mismatches, HDMI interruptions, congestion hypotheses, output routing, lost redundancy, missing access services, expired observation windows and specialist holds. It uses no random input or live measurements.

The [operations schema](../contracts/av-operations.schema.json) describes the versioned plan envelope. The [incident schema](../contracts/av-incident.schema.json) describes one incident with its bounded observations and optional retest attempt. Schema validation checks shape and types. The Python contracts additionally check exact route bindings, chronology, permissions at the attestation boundary and retest criteria. Live equipment operation and independent professional field review were outside this evaluation.
