"""Reproducible signal and fault estimates for a fictional LED installation."""

import argparse
from dataclasses import asdict, replace
from fractions import Fraction

from .led_evidence import exact_json
from .led_faults import FeedObservation, RunObservation, Snapshot, State, diagnose
from .led_planning import estimate, panel_layout
from .led_types import (
    Address, Cabinet, CabinetProfile, DeviceRevision, EDID, EDIDOrigin, Feed, InputPort, Mode, PanelTiming, Plan,
    PortLimit, Processor, ProcessorPort, ProcessorProfile, Raster, Role, Run, ServerOutput, ServerProfile,
    Window, WireModel,
)
from .signal_budget import Sampling
from .signal_types import Clock, ClockMethod, Connector

CANVAS = Raster(768, 216)
RATE = Fraction(60_000, 1001)
MODE = Mode(CANVAS, RATE, 10, Sampling.RGB)
PANEL = PanelTiming(Fraction(3840), 16, 13)
CLOCK = Clock(ClockMethod.GENLOCK, "synthetic-reference", "fixture-trilevel", RATE)
FEED_WIRE = WireModel(Fraction(11, 10), Fraction(5, 4), Fraction(1), Fraction(1_000_000), "fixture-server-wire")
PANEL_WIRE = WireModel(Fraction(1), Fraction(5, 4), Fraction(21, 20), Fraction(0), "fixture-panel-wire")


def wall() -> Plan:
    cabinets = CabinetProfile(DeviceRevision("Synthetic", "Tile-A", "board-2", "receiver-3"),
                              Fraction(5, 2), Fraction(5, 2), Raster(64, 36), Raster(3, 3), (PANEL,))
    tiles = tuple(Cabinet(f"tile-{row * 4 + col + 1}", cabinets, col * 192, row * 108)
                  for row in range(2) for col in range(4))
    source = ServerProfile(DeviceRevision("Synthetic", "Render-A", "gpu-2", "driver-7"),
                           Connector.DISPLAYPORT, (MODE,), Fraction(500_000_000), FEED_WIRE.basis)
    controller = ProcessorProfile(
        DeviceRevision("Synthetic", "Processor-A", "board-4", "firmware-5"), MODE, PANEL,
        replace(MODE, bits_per_component=8), Raster(800, 300), 180_000,
        (InputPort("in-1", Connector.DISPLAYPORT, Fraction(500_000_000), FEED_WIRE.basis),),
        tuple(ProcessorPort(f"out-{key}", Connector.RJ45, "fixture-tile-link",
                            PortLimit(100_000, 5, Fraction(200_000_000), PANEL_WIRE.basis))
              for key in range(1, 4)),
    )
    edid = EDID("synthetic-edid-revision-1", EDIDOrigin.SYNTHETIC, (MODE,), MODE)
    outputs = []
    processors = []
    feeds = []
    runs = []
    for line, role in (("a", Role.PRIMARY), ("b", Role.BACKUP)):
        outputs.append(ServerOutput(f"server-{line}", f"server-domain-{line}", source, MODE, CLOCK))
        processors.append(Processor(f"processor-{line}", f"processor-domain-{line}", controller,
                                    Window(0, 0, CANVAS), CLOCK))
        # Each controller has its own primary input. Backup applies to its panel routes.
        feeds.append(Feed(f"feed-{line}", f"feed-domain-{line}", f"server-{line}", f"processor-{line}", "in-1",
                          Role.PRIMARY, edid, FEED_WIRE))
        for row in range(2):
            addresses = tuple(Address(slot + 1, tiles[row * 4 + slot].id) for slot in range(4))
            runs.append(Run(f"processor-{line}", f"out-{row + 1}", f"run-domain-{line}-{row + 1}",
                            role, PANEL_WIRE, addresses))
    return Plan(CANVAS, tiles, tuple(outputs), tuple(processors), tuple(feeds), tuple(runs), CLOCK, "sync-distribution")


def baseline(plan: Plan) -> Snapshot:
    return Snapshot("synthetic-complete-observation",
                    tuple(FeedObservation(feed.id, State.UP, MODE, CLOCK) for feed in plan.feeds),
                    tuple(RunObservation(*run.key, State.UP, PANEL, run.addresses) for run in plan.runs))


def scenarios(plan: Plan) -> tuple[Snapshot, ...]:
    observed = baseline(plan)
    feed, other_feed = observed.feeds
    first, *other_runs = observed.runs
    slots = first.addresses
    assert slots is not None
    wrong = (replace(slots[0], cabinet=slots[1].cabinet), replace(slots[1], cabinet=slots[0].cabinet), *slots[2:])
    return (
        observed,
        replace(observed, reference="primary-cabinet-addresses-swapped", runs=(replace(first, addresses=wrong), *other_runs)),
        replace(observed, reference="wrong-primary-processor-raster",
                feeds=(replace(feed, input_mode=replace(MODE, raster=Raster(800, 216))), other_feed)),
        replace(observed, reference="primary-processor-output-dropped", runs=(replace(first, state=State.FAILED), *other_runs)),
        replace(observed, reference="media-server-output-dropped", dropped_server_outputs=frozenset({"server-a"})),
        replace(observed, reference="primary-feed-failed", feeds=(replace(feed, state=State.FAILED), other_feed)),
        replace(observed, reference="input-refresh-60-vs-60000-over-1001",
                feeds=(replace(feed, input_mode=replace(MODE, refresh_hz=Fraction(60))), other_feed)),
        replace(observed, reference="optical-cabinet-refresh-mismatch",
                runs=(replace(first, panel_timing=replace(PANEL, refresh_hz=Fraction(1920))), *other_runs)),
        replace(observed, reference="physical-cabinet-missing", missing_cabinets=frozenset({"tile-1"})),
        replace(observed, reference="both-controller-domains-down",
                failed_domains=frozenset({"processor-domain-a", "processor-domain-b"})),
        replace(observed, reference="shared-sync-distribution-down", failed_domains=frozenset({"sync-distribution"})),
        Snapshot("no-observations"),
    )


def signal_report() -> dict[str, object]:
    plan = wall()
    layout = panel_layout(Raster(700, 200), plan.cabinets[0].profile, Fraction(1, 10))
    return {
        "schema_version": 1,
        "fixture": "synthetic-led-wall",
        "scope": "signal_planning_and_diagnostic_model_only",
        "assumptions": [
            "Uncompressed active picture with explicit overhead factors and fixed rates for each link.",
            "Constant-rate estimates under the exact declared mode and cabinet scan profile.",
            "Reserved capacity for both routed banks. No contention, compression or unlisted failover dependencies modeled.",
            "Physical dimensions describe nominal pixel pitch extents. They exclude cabinet gaps, supports and tolerances.",
            "No electrical, thermal, structural or operational approval.",
        ],
        "layout": asdict(layout),
        "signal": asdict(estimate(plan)),
        "scenarios": [asdict(diagnose(plan, snapshot)) for snapshot in scenarios(plan)],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", choices=("report", "plan", "observations"), default="report", nargs="?")
    command = parser.parse_args(argv).artifact
    if command == "plan":
        value = {"schema_version": 1, "plan": asdict(wall())}
    elif command == "observations":
        value = {"schema_version": 1, "snapshot": asdict(baseline(wall()))}
    else:
        value = signal_report()
    print(exact_json(value, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
