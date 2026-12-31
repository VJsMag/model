"""Run a synthetic fixture or a privately staged audiovisual system proposal."""

import argparse
from dataclasses import asdict
from datetime import date
from fractions import Fraction
import json
from pathlib import Path
import re
import sys
from typing import Any

from .digital_twin import Simulator
from .led_types import Raster
from .signal_budget import LatencyStage, Sampling, TimingBasis
from .signal_types import (
    Audio, Clock, ClockMethod, Connector, Data, Device, Direction, Equipment, Essence, Format, HopKind,
    PathHop, Port, Protocol, Scan, Segment, Transport, Video,
)
from .twin_fixtures import AS_OF, NAMES, fixture
from .twin_types import (
    AudioLimits, Component, Conversion, Failover, Fault, FaultKind, HopTiming, Route, Scenario, Service,
    Throw, Traffic, Twin, VideoLimits,
)
from .workstation_files import atomic_write, json_private, keys, scalar


def _fraction(value: object) -> Fraction:
    if type(value) is int and abs(value) < 10**18:
        return Fraction(value)
    if type(value) is not str or re.fullmatch(r"-?[0-9]{1,18}(?:/[0-9]{1,18})?", value) is None:
        raise ValueError("exact_rational_required")
    try:
        return Fraction(value)
    except ZeroDivisionError:
        raise ValueError("invalid_twin_denominator") from None


def _optional(value: object) -> Fraction | None:
    return None if value is None else _fraction(value)


def _array(raw: object, limit: int) -> list:
    if type(raw) is not list or len(raw) > limit:
        raise ValueError("twin_collection_limit")
    return raw


def _component(raw: object) -> Component:
    item = keys(raw, "device requires domains video audio throw fabric_bit_s")
    device = keys(item["device"], "id model equipment firmware manufacturer_url availability eol_on")
    gear = Device(device["id"], device["model"], Equipment(device["equipment"]), device["firmware"],
                  scalar(device["manufacturer_url"], 1024) if device["manufacturer_url"] is not None else None,
                  device["availability"],
                  date.fromisoformat(device["eol_on"]) if device["eol_on"] is not None else None)
    video = None
    if item["video"] is not None:
        row = keys(item["video"], "max_width max_height max_refresh_hz max_processing_pixels_s native_raster")
        raster = Raster(**keys(row["native_raster"], "width height")) if row["native_raster"] is not None else None
        video = VideoLimits(row["max_width"], row["max_height"], _fraction(row["max_refresh_hz"]),
                            _optional(row["max_processing_pixels_s"]), raster)
    audio = AudioLimits(**keys(item["audio"], "max_channels max_sample_rate_hz")) if item["audio"] is not None else None
    throw = None
    if item["throw"] is not None:
        geometry = keys(item["throw"], "distance_m image_width_m min_ratio max_ratio")
        throw = Throw(**{name: _fraction(value) for name, value in geometry.items()})
    return Component(gear, tuple(_array(item["requires"], 16)), tuple(_array(item["domains"], 16)), video, audio,
                     throw, _optional(item["fabric_bit_s"]))


def _format(kind: Essence, raw: object) -> Format | None:
    if raw is None:
        return None
    if kind is Essence.VIDEO:
        row = keys(raw, "width height fps refresh_hz scan codec sampling bit_depth primaries transfer matrix range container")
        return Video(**{**row, "fps": _fraction(row["fps"]), "refresh_hz": _optional(row["refresh_hz"]),
                        "scan": Scan(row["scan"]), "sampling": Sampling(row["sampling"])})
    if kind is Essence.AUDIO:
        return Audio(**keys(raw, "sample_rate_hz channels bit_depth codec container"))
    row = keys(raw, "layout rate")
    return Data(row["layout"], _optional(row["rate"]))


def _port(raw: object) -> Port:
    row = keys(raw, "id device direction essence protocol revision profile connector transport format clock")
    kind = Essence(row["essence"])
    clock = None
    if row["clock"] is not None:
        item = keys(row["clock"], "method domain profile rate_hz")
        clock = Clock(ClockMethod(item["method"]), item["domain"], item["profile"], _optional(item["rate_hz"]))
    return Port(row["id"], row["device"], Direction(row["direction"]), kind,
                Protocol(row["protocol"]) if row["protocol"] is not None else None, row["revision"], row["profile"],
                Connector(row["connector"]) if row["connector"] is not None else None,
                Transport(row["transport"]) if row["transport"] is not None else None, _format(kind, row["format"]), clock)


def _hop(raw: object) -> PathHop:
    row = keys(raw, "id source sink kind segment wire_bit_s medium capacity_wire_bit_s")
    return PathHop(row["id"], row["source"], row["sink"], HopKind(row["kind"]), row["segment"],
                   _optional(row["wire_bit_s"]), row["medium"], _optional(row["capacity_wire_bit_s"]))


def _segment(raw: object) -> Segment:
    row = keys(raw, "id capacity_wire_bit_s target_fraction background_wire_bit_s performance_required")
    return Segment(row["id"], _fraction(row["capacity_wire_bit_s"]), _fraction(row["target_fraction"]),
                   _optional(row["background_wire_bit_s"]), row["performance_required"])


def _timing(raw: object) -> HopTiming:
    row = keys(raw, "hop stage")
    stage = keys(row["stage"], "label seconds basis provenance")
    return HopTiming(row["hop"], LatencyStage(scalar(stage["label"]), _optional(stage["seconds"]), TimingBasis(stage["basis"]),
                                              scalar(stage["provenance"], 256)))


def _route(raw: object) -> Route:
    row = keys(raw, "id hops")
    return Route(row["id"], tuple(_array(row["hops"], 24)))


def _service(raw: object) -> Service:
    row = keys(raw, "id target routes requires priority failover latency_limit_ms")
    return Service(row["id"], row["target"], tuple(_route(route) for route in _array(row["routes"], 6)),
                   tuple(_array(row["requires"], 12)), row["priority"], Failover(row["failover"]),
                   _optional(row["latency_limit_ms"]))


def plan(raw: object) -> tuple[Twin, date]:
    envelope = keys(raw, "schema as_of twin")
    if type(envelope["schema"]) is not int or envelope["schema"] != 1:
        raise ValueError("invalid_twin_plan_schema")
    row = keys(envelope["twin"], "id components ports hops services segments domains conversions timing")
    twin = Twin(row["id"], tuple(_component(item) for item in _array(row["components"], 48)),
                tuple(_port(item) for item in _array(row["ports"], 160)),
                tuple(_hop(item) for item in _array(row["hops"], 160)),
                tuple(_service(item) for item in _array(row["services"], 32)),
                tuple(_segment(item) for item in _array(row["segments"], 32)), tuple(_array(row["domains"], 32)),
                tuple(Conversion(**keys(item, "hop binding")) for item in _array(row["conversions"], 48)),
                tuple(_timing(item) for item in _array(row["timing"], 160)))
    return twin, date.fromisoformat(envelope["as_of"])


def _fault(raw: object) -> Fault:
    row = keys(raw, "kind id")
    return Fault(FaultKind(row["kind"]), row["id"])


def _traffic(raw: object) -> Traffic:
    row = keys(raw, "segment background_wire_bit_s")
    return Traffic(row["segment"], _fraction(row["background_wire_bit_s"]))


def scenario(raw: object) -> Scenario:
    row = keys(raw, "faults traffic manual_switches")
    return Scenario(tuple(_fault(item) for item in _array(row["faults"], 24)),
                    tuple(_traffic(item) for item in _array(row["traffic"], 32)), tuple(_array(row["manual_switches"], 32)))


def _encode(value: object) -> str:
    if type(value) is Fraction:
        return str(value)
    if type(value) is date:
        return value.isoformat()
    raise TypeError("invalid_twin_reporting_value")


def serializable(value: object) -> Any:
    return json.loads(json.dumps(value, default=_encode, allow_nan=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--fixture", choices=NAMES)
    source.add_argument("--plan", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--emit-plan", action="store_true", help="Export the versioned JSON for a fixture")
    action.add_argument("--audit", action="store_true", help="Analyze single losses on healthy baseline paths")
    action.add_argument("--scenario", type=Path, help="Apply a private fault, traffic and manual switch request")
    parser.add_argument("--output", type=Path, help="Write JSON to a new owner-only file outside Git")
    args = parser.parse_args(argv)
    if (args.plan or args.scenario) and args.output is None:
        parser.error("a private proposal or scenario requires --output")
    if args.emit_plan and not args.fixture:
        parser.error("--emit-plan requires --fixture")
    try:
        twin, on = plan(json_private(args.plan)) if args.plan else (fixture(args.fixture), AS_OF)
        if args.emit_plan:
            report = {"schema": 1, "as_of": on, "twin": asdict(twin)}
        else:
            engine = Simulator(twin, on=on)
            output = engine.audit() if args.audit else engine.simulate(scenario(json_private(args.scenario)) if args.scenario else Scenario())
            report = {"schema": 1, **asdict(output)}
        if args.output is not None:
            atomic_write(args.output, serializable(report))
            print('{"status":"simulation_report_written"}')
        else:
            print(json.dumps(report, default=_encode, sort_keys=True, indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, RecursionError):
        print('{"error":"invalid_or_unavailable_twin_input"}', file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
