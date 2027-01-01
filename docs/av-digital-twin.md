# Offline audiovisual digital twin

Evaluate a proposed AV installation from declared capabilities, signal paths and failure assumptions. The twin reuses the repository's typed signal graph for directional ports, exact formats, rational frame rates, connector and transport compatibility, firmware and clock domains. It also checks aggregate active resources and the consequences of losing a shared dependency. Every result is labeled `simulation_from_declared_inputs`. The signal graph's separate evidence-backed assessment still requires reviewed evidence. [Signal engineering](signal-engineering.md)

## Run a rehearsal

Run a built-in synthetic plan with the locked Python 3.12 environment. The command writes a JSON simulation to stdout.

```sh
uv run --offline --locked --no-sync python -m vjsmag.twin_cli --fixture festival-stage --audit
```

The other fixture names are `immersive-exhibition`, `projection-mapping` and `performance-venue`. For a private proposal, export a complete version-1 JSON template into an owner-only directory outside Git. Edit a private copy for the proposed installation. The same CLI reads that plan and writes a new owner-only report. It prints only a status for a privately staged input.

```sh
umask 077
uv run --offline --locked --no-sync python -m vjsmag.twin_cli \
  --fixture festival-stage --emit-plan --output "$private/twin.json"

uv run --offline --locked --no-sync python -m vjsmag.twin_cli \
  --plan "$private/twin.json" --scenario "$private/scenario.json" \
  --output "$private/simulation.json"
```

The plan's top-level fields are `schema`, `as_of` and `twin`. The exported template includes all fields, including nullable values. Use decimal integers or rational strings such as `"60000/1001"` for exact quantities. The optional scenario is a separate JSON file. This example shuts down the main playback server and leaves all traffic and switching assumptions at their base values.

```json
{
  "faults": [{"kind": "device", "id": "main-server"}],
  "traffic": [],
  "manual_switches": []
}
```

Use `device`, `hop`, `segment` or `domain` for the fault kind. A traffic override is an object containing a `segment` ID and its scenario-specific `background_wire_bit_s`. Add a service ID to `manual_switches` to simulate an operator taking a viable alternate after the primary fails. Use `--audit` on a fixture or plan to start from its healthy declared baseline and replay each single loss in the active paths and their dependency graph. Exit status 0 means the CLI produced a report. A successfully evaluated proposal may have blocked services. Invalid or unavailable input exits 2.

## Model a system

| Contract | What to provide |
| --- | --- |
| Component | A versioned `Device` with its exact logical ports. Equipment roles cover projectors, LED walls, media servers, cameras, audio interfaces, network switches, controllers and converters. Optional rated caps include raster, refresh, active pixel processing rate, channel count, sample rate, internal switch throughput and planar projector throw range. |
| Hop | An external directed link or an explicit ingress-to-egress transfer inside one component. Declare each IP link's directional bottleneck, wire rate and background traffic. |
| Conversion | A converter mode pinned to the exact input and output ports and firmware. Trusted Python callers can calculate the declaration digest with `Simulator.graph.hop_binding(hop_id)`. Preserve a reviewed record of why the exact transformation is assumed. The simulator checks the digest and labels successful propagation as simulated. A change to either mode or firmware requires a new pin or matching current reviewed specifications from a trusted host. |
| Route and service | An ordered list of connected hops for each service, with primary first and any alternates next. All alternates must deliver the same essence, format and clock to the named target device. The operator establishes that these feeds carry equivalent content. Set priority and choose whether switching requires an operator or is assumed automatic. |
| Dependency graph | Declare upstream components, shared failure domains and required services, including a separate matching reference service for shared genlock or PTP. The simulator rejects dependency cycles and reports the prerequisite that blocked a service. |
| Latency | Provide a service budget in milliseconds and per-hop ratings or estimates in seconds, each with provenance. The total is an exact sum when every stage is present. Use the independent signal-engineering workflow for actual measured stages. |

The Python entry point is [`Simulator`](../src/vjsmag/digital_twin.py). The immutable [simulation contracts](../src/vjsmag/twin_types.py) can also be constructed directly. Use `simulate` for a single scenario and `audit` for a bounded set of single-fault replays. The inputs allow up to 48 components, 160 ports and hops, 32 services and six routes per service. The simulator evaluates declared paths and fails closed on disconnected transfers, unknown equipment revisions, mismatched clocks and unpinned converter modes. Routes blocked by an unknown stay distinct from format disagreements and failed capacity checks through the structured finding and hop verdicts.

The allocator evaluates prerequisite services first, then ready services by priority and ID. It chooses the first viable route and reserves only active transmissions. A shared logical hop is counted once. Each active IP hop reserves its supplied wire rate on its declared directional segment. A switch fabric counts ingress rates for each selected forwarding transfer, so a replicated transfer uses its own allowance. Non-IP fan-out needs explicit distribution. Video processing demand sums active pixels per second independently for input and output on each device. Audio caps apply to each declared logical mode. These rules describe scenario arithmetic. Background traffic, queue dynamics, startup order, multicast behavior, switch configuration and authentic failover timing need site evidence.

The LED fixture uses the native canvas from the existing cabinet planning calculation. The twin checks whether its selected feed fits that raster. Use the separate display planner for cabinet addressing, processor headroom and wiring. The projection check compares axial distance divided by active width with a declared lens range for a fronto-parallel plane. Advanced geometry, optical alignment, calibration, occlusion and photometry require their own inputs and procedures. [LED display planning](led-display-planning.md)

## Synthetic replay results

Each count below comes from the built-in audit. A trial can interrupt one service while leaving others available. The coverage excludes services already blocked in the baseline and spare paths that were idle in that baseline.

| Fixture | Baseline services available | Single faults replayed | Trials interrupting at least one baseline service | Typical finding |
| --- | ---: | ---: | ---: | --- |
| Festival stage | 2 | 7 | 4 | Three primary-path faults switch to the spare. The shared clock or stage failure domain can still interrupt LED playback. |
| Immersive exhibition | 2 | 12 | 12 | Losing the west switch pushes the proposed east path to 195 Mbit/s against a 160 Mbit/s planning ceiling. The same alternate fits if the competing monitor feed is down. |
| Projection mapping installation | 3 | 10 | 10 | The tracking feed requires the exact converter mode. Its synthetic estimated and rated stages sum to 5 ms. A failed tracking prerequisite interrupts both projection services in the declared plan. |
| Audiovisual performance venue | 3 | 9 | 9 | Two audio-route faults have an available manual alternative. The shared PTP path can interrupt both audio routes while operator cues remain available. |

The simulator supports read-only planning and reversible edits to a proposed configuration. Use actual equipment records and field measurements for commissioning. Physical installation, electrical work, rigging and venue safety decisions require the relevant qualified personnel. No field validation or measurements were performed for these fixtures. [#20](https://github.com/VJsMag/model/issues/20) · [#41](https://github.com/VJsMag/model/issues/41) · [#42](https://github.com/VJsMag/model/issues/42) · [#43](https://github.com/VJsMag/model/issues/43) · [#52](https://github.com/VJsMag/model/issues/52)
