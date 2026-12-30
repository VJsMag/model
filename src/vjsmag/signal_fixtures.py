"""Public synthetic rigs and their reproducible offline decision reports."""

import argparse
from dataclasses import asdict, dataclass, replace
from datetime import date
from fractions import Fraction
import json

from .signal_budget import LatencyStage, Sampling, TimingBasis, frame_delay, packetized, video_payload
from .signal_types import (
    Audio, Clock, ClockMethod, Connector, Data, Device, Direction, Equipment, Essence, HopKind, PathHop,
    Port, Protocol, Scan, Segment, Transport, Video,
)
from .signals import Reference, ReviewedSpecifications, SignalGraph, Specification, SpecificationKind

AS_OF = date(2026, 6, 1)
FPS = Fraction(60_000, 1001)
FREE = Clock(ClockMethod.FREE)
VIDEO = Video(1920, 1080, FPS, FPS, Scan.PROGRESSIVE, "uncompressed", Sampling.YUV_422, 10,
              "bt709", "bt709", "bt709", "limited")
CLOCK = Clock(ClockMethod.GENLOCK, "fixture-reference-a", "tri-level", FPS)
PTP = Clock(ClockMethod.PTP, "fixture-ptp-20", "fixture-media-profile")
HDMI = (Protocol.HDMI, Connector.HDMI, Transport.TMDS)
SDI = (Protocol.SDI, Connector.BNC, Transport.SDI_COAX)
NDI = (Protocol.NDI, Connector.RJ45, Transport.IP)
MIDI = (Protocol.MIDI, Connector.DIN5, Transport.MIDI_SERIAL)
GENLOCK = (Protocol.GENLOCK, Connector.BNC, Transport.ANALOG)
AES67 = (Protocol.AES67, Connector.RJ45, Transport.IP)
ARTNET = (Protocol.ARTNET, Connector.RJ45, Transport.IP)
SACN = (Protocol.SACN, Connector.RJ45, Transport.IP)


@dataclass(frozen=True)
class Rig:
    id: str
    devices: tuple[Device, ...]
    ports: tuple[Port, ...]
    hops: tuple[PathHop, ...]
    segments: tuple[Segment, ...] = ()
    unreviewed: tuple[str, ...] = ()

    def graph(self) -> SignalGraph:
        return SignalGraph(self.devices, self.ports, self.hops, self.segments)

    def authority(self, graph: SignalGraph) -> ReviewedSpecifications:
        # These are generated synthetic controls. Real topology files never instantiate authority.
        records = (
            (kind, key, binding(key))
            for kind, keys, binding in (
                ("ports", (item.id for item in self.ports), graph.port_binding),
                ("hops", (item.id for item in self.hops), graph.hop_binding),
            )
            for key in keys if key not in self.unreviewed
        )
        return ReviewedSpecifications(Specification(
            digest, Reference(f"urn:vjsmag:synthetic:{self.id}", "r1", f"{kind}/{key}"),
            SpecificationKind.MANUFACTURER, AS_OF,
        ) for kind, key, digest in records)


def _port(
    id: str, device: str, direction: Direction, essence: Essence,
    wire: tuple[Protocol, Connector, Transport], mode: Video | Audio | Data, clock: Clock | None = None,
    *, profile: str = "fixture-mode",
) -> Port:
    protocol, connector, transport = wire
    return Port(id, device, direction, essence, protocol, "fixture-revision-1", profile, connector, transport, mode, clock)


def _pair(
    id: str, essence: Essence, wire: tuple[Protocol, Connector, Transport], mode: Video | Audio | Data,
    clock: Clock | None = None, *, profile: str = "fixture-mode",
) -> Rig:
    devices = (
        Device("source", "Fixture Sender", Equipment.SERVER, "1.2", "https://devices.example.invalid/source"),
        Device("sink", "Fixture Receiver", Equipment.CAPTURE, "2.3", "https://devices.example.invalid/sink"),
    )
    ports = (
        _port("out", "source", Direction.OUT, essence, wire, mode, clock, profile=profile),
        _port("in", "sink", Direction.IN, essence, wire, mode, clock, profile=profile),
    )
    return Rig(id, devices, ports, (PathHop("wire", "out", "in", medium="Fixture path 1"),))


VIDEO_PAIR = _pair("physical_pair", Essence.VIDEO, HDMI, VIDEO, FREE)
CAPTURE_MODE = replace(VIDEO, refresh_hz=None)
BRIDGE = Device("bridge", "Fixture Video Bridge", Equipment.CONVERTER, "3.4")
PHYSICAL = Rig("physical_chain", VIDEO_PAIR.devices + (BRIDGE,), (
    VIDEO_PAIR.ports[0],
    _port("bridge-in", "bridge", Direction.IN, Essence.VIDEO, HDMI, VIDEO, FREE),
    _port("bridge-out", "bridge", Direction.OUT, Essence.VIDEO, SDI, CAPTURE_MODE, FREE),
    _port("capture-in", "sink", Direction.IN, Essence.VIDEO, SDI, CAPTURE_MODE, FREE),
), (
    PathHop("hdmi", "out", "bridge-in", medium="Fixture HDMI cable",
            wire_bit_s=Fraction(4_000_000_000), capacity_wire_bit_s=Fraction(6_000_000_000)),
    PathHop("converter", "bridge-in", "bridge-out", HopKind.CONVERSION),
    PathHop("sdi", "bridge-out", "capture-in", medium="Fixture SDI coax",
            wire_bit_s=Fraction(2_900_000_000), capacity_wire_bit_s=Fraction(3_000_000_000)),
))
NDI_BASE = _pair("ndi_receiver", Essence.VIDEO, NDI, replace(VIDEO, codec="fixture-ndi-codec", refresh_hz=None), FREE,
                 profile="fixture-ndi-high-bandwidth")
NDI_RIG = replace(NDI_BASE, hops=(replace(NDI_BASE.hops[0], segment="fabric-rx", wire_bit_s=Fraction(120_000_000)),),
                  segments=(Segment("fabric-rx", Fraction(1_000_000_000), Fraction(4, 5), Fraction(40_000_000)),))
CONTROLLER = _pair("midi_controller", Essence.CONTROL, MIDI, Data("fixture note-on mapping, channel 1"))
GENLOCK_PAIR = _pair("genlock_reference", Essence.SYNC, GENLOCK, Data("fixture tri-level reference"), CLOCK)
AUDIO_PAIR = _pair("aes67_audio", Essence.AUDIO, AES67, Audio(48_000, 2, 24, "pcm"), PTP)
ARTNET_PAIR = _pair("lighting", Essence.CONTROL, ARTNET, Data("fixture universe mapping 1"))


def _sink(rig: Rig, id: str, **changes) -> Rig:
    return replace(rig, id=id, ports=(rig.ports[0], replace(rig.ports[1], **changes)))


def _hop(rig: Rig, id: str, **changes) -> Rig:
    return replace(rig, id=id, hops=(replace(rig.hops[0], **changes),))


def _network_load(id: str, other_bit_s: int | None, *, reservation: Fraction | None = NDI_RIG.hops[0].wire_bit_s) -> Rig:
    background = None if other_bit_s is None else Fraction(other_bit_s)
    segment = replace(NDI_RIG.segments[0], background_wire_bit_s=background)
    return replace(_hop(NDI_RIG, id, wire_bit_s=reservation), segments=(segment,))


# Fault definitions are plain synthetic topology data. Expected outcomes are pinned in tests.
FAULTS = (
    _sink(VIDEO_PAIR, "output_to_output", direction=Direction.OUT),
    replace(VIDEO_PAIR, id="input_to_input", ports=(replace(VIDEO_PAIR.ports[0], direction=Direction.IN), VIDEO_PAIR.ports[1])),
    replace(VIDEO_PAIR, id="internal_transfer_crosses_devices",
            ports=(replace(VIDEO_PAIR.ports[0], direction=Direction.IN), replace(VIDEO_PAIR.ports[1], direction=Direction.OUT)),
            hops=(replace(VIDEO_PAIR.hops[0], kind=HopKind.PASSTHROUGH, medium=None),)),
    _sink(VIDEO_PAIR, "audio_video_cross", essence=Essence.AUDIO, format=Audio(48_000, 2, 24, "pcm")),
    replace(VIDEO_PAIR, id="firmware_missing", devices=(VIDEO_PAIR.devices[0], replace(VIDEO_PAIR.devices[1], firmware=None))),
    _sink(VIDEO_PAIR, "protocol_revision_missing", revision=None),
    _sink(VIDEO_PAIR, "revision_interoperation", revision="fixture-revision-2"),
    _sink(VIDEO_PAIR, "connector_missing", connector=None),
    _sink(VIDEO_PAIR, "unknown_transport", transport=Transport.SDI_COAX),
    _hop(VIDEO_PAIR, "cable_missing", medium=None),
    replace(VIDEO_PAIR, id="endpoint_uncited", unreviewed=("in",)),
    replace(VIDEO_PAIR, id="link_uncited", unreviewed=("wire",)),
    replace(PHYSICAL, id="converter_uncited", unreviewed=("converter",)),
    _sink(VIDEO_PAIR, "rate_5994_to_60", format=replace(VIDEO, fps=Fraction(60))),
    _sink(VIDEO_PAIR, "refresh_only", format=replace(VIDEO, refresh_hz=Fraction(60))),
    _sink(VIDEO_PAIR, "raster_differs", format=replace(VIDEO, width=1280, height=720)),
    _sink(VIDEO_PAIR, "scan_differs", format=replace(VIDEO, scan=Scan.INTERLACED)),
    _sink(VIDEO_PAIR, "color_differs", format=replace(VIDEO, transfer="fixture-hdr", bit_depth=12)),
    _sink(VIDEO_PAIR, "codec_differs", format=replace(VIDEO, codec="fixture-compressed")),
    _sink(VIDEO_PAIR, "container_differs", format=replace(VIDEO, container="fixture-container")),
    _sink(AUDIO_PAIR, "sample_rate_differs", format=Audio(96_000, 2, 24, "pcm")),
    _sink(GENLOCK_PAIR, "genlock_domain_differs", clock=replace(CLOCK, domain="fixture-reference-b")),
    _sink(GENLOCK_PAIR, "genlock_rate_differs", clock=replace(CLOCK, rate_hz=Fraction(60))),
    _sink(GENLOCK_PAIR, "genlock_profile_differs", clock=replace(CLOCK, profile="fixture-other-reference")),
    _sink(GENLOCK_PAIR, "genlock_reference_missing", clock=replace(CLOCK, domain=None)),
    _sink(ARTNET_PAIR, "artnet_to_sacn", protocol=Protocol.SACN),
    _network_load("network_background_unknown", None),
    _network_load("network_congestion", 850_000_000),
    _network_load("network_wire_rate_unknown", 10_000_000, reservation=None),
    _hop(VIDEO_PAIR, "wire_rating_exceeded", wire_bit_s=Fraction(4_000_000_000),
         capacity_wire_bit_s=Fraction(3_000_000_000)),
)

RIGS = (PHYSICAL, NDI_RIG, CONTROLLER, GENLOCK_PAIR)


def report(rig: Rig) -> dict:
    graph = rig.graph()
    authority = rig.authority(graph)
    result = graph.path(tuple(hop.id for hop in rig.hops), on=AS_OF, evidence=authority)
    return {"synthetic": True, "as_of": AS_OF, "rig": asdict(rig), "decision": asdict(result)}


def calculation_report() -> dict:
    picture = video_payload(VIDEO.width, VIDEO.height, VIDEO.fps, VIDEO.bit_depth, VIDEO.sampling)
    wire = packetized(100_000_000, 1200, 78)
    stages = {
        "hdmi": LatencyStage("fixture_frame_buffer", frame_delay(1, FPS), TimingBasis.ESTIMATED, "1 frame at 60000/1001 fps"),
        "converter": LatencyStage("fixture_processor_rating", Fraction(2, 1000), TimingBasis.RATED, "synthetic rating, mode A"),
    }
    latency = PHYSICAL.graph().path_latency(("hdmi", "converter", "sdi"), stages, limit_ms=50)
    return {"synthetic": True, "picture": asdict(picture), "packet_example": asdict(wire),
            "latency": asdict(latency)}


def _json_value(value: object) -> str:
    if isinstance(value, Fraction):
        return str(value)
    if type(value) is date:
        return value.isoformat()
    raise TypeError("invalid_fixture_report_value")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vjsmag.signal_fixtures")
    parser.add_argument("report", choices=("rigs", "faults", "calculations"))
    args = parser.parse_args(argv)
    if args.report == "calculations":
        result: object = calculation_report()
    else:
        rigs = RIGS if args.report == "rigs" else FAULTS
        result = [report(rig) for rig in rigs]
    print(json.dumps(result, indent=2, sort_keys=True, default=_json_value))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
