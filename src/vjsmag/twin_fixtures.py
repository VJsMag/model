"""Public, deliberately synthetic configurations for replay and review."""

from dataclasses import replace
from datetime import date
from fractions import Fraction

from .led_fixtures import wall
from .led_planning import estimate
from .signal_budget import LatencyStage, TimingBasis
from .signal_fixtures import AES67, CLOCK, FREE, GENLOCK, HDMI, MIDI, NDI, PTP, SDI, VIDEO
from .signal_types import (
    Audio, Clock, Connector, Data, Device, Direction, Equipment, Essence, Format, HopKind, PathHop,
    Port, Protocol, Segment, Transport,
)
from .signals import SignalGraph
from .twin_types import (
    AudioLimits, Component, Conversion, Failover, HopTiming, Route, Service, Throw, Twin, VideoLimits,
)

AS_OF = date(2026, 6, 1)
NAMES = ("festival-stage", "immersive-exhibition", "projection-mapping", "performance-venue")
TYPE_WIRE = tuple[Protocol, Connector, Transport]
SHOW_VIDEO = VideoLimits(1920, 1080, Fraction(60))
SDI_VIDEO = replace(VIDEO, refresh_hz=None)
NDI_VIDEO = replace(SDI_VIDEO, codec="synthetic-compressed-video")
AUDIO = Audio(48_000, 2, 24, "pcm")
CLOCK_WIRE = (Protocol.PTP, Connector.RJ45, Transport.IP)


class _Rig:
    def __init__(self) -> None:
        self.components: list[Component] = []
        self.ports: list[Port] = []
        self.hops: list[PathHop] = []
        self.timing: list[HopTiming] = []
        self.services: list[Service] = []
        self.convert: list[str] = []

    def device(self, identifier: str, kind: Equipment, *, requires: tuple[str, ...] = (), domains: tuple[str, ...] = (),
               video: VideoLimits | None = None, audio: AudioLimits | None = None, throw: Throw | None = None,
               fabric: int | None = None) -> None:
        self.components.append(Component(Device(identifier, f"Synthetic {identifier}", kind, "fixture-1"),
                                         requires, domains, video, audio, throw, Fraction(fabric) if fabric else None))

    def link(self, name: str, sender: str, receiver: str, kind: Essence, wire: TYPE_WIRE, mode: Format,
             *, clock: Clock | None = None, segment: str | None = None, rate: int | None = None) -> str:
        protocol, connector, transport = wire
        self.ports.extend((
            Port(name + "-out", sender, Direction.OUT, kind, protocol, "fixture-1", "fixture-profile",
                 connector, transport, mode, clock),
            Port(name + "-in", receiver, Direction.IN, kind, protocol, "fixture-1", "fixture-profile",
                 connector, transport, mode, clock),
        ))
        self.hops.append(PathHop(name, name + "-out", name + "-in", segment=segment,
                                 medium="synthetic logical IP path" if segment else "synthetic wired link",
                                 wire_bit_s=Fraction(rate) if rate else None))
        return name

    def transfer(self, name: str, ingress: str, egress: str, kind: HopKind = HopKind.PASSTHROUGH) -> str:
        self.hops.append(PathHop(name, ingress + "-in", egress + "-out", kind))
        if kind is HopKind.CONVERSION:
            self.convert.append(name)
        return name

    def service(self, name: str, target: str, primary: tuple[str, ...], alternate: tuple[str, ...] = (),
                *, requires: tuple[str, ...] = (), priority: int = 100, automatic: bool = False,
                latency_ms: Fraction | None = None) -> None:
        routes = (Route("primary", primary),) + ((Route("alternate", alternate),) if alternate else ())
        self.services.append(Service(name, target, routes, requires, priority,
                                     Failover.AUTOMATIC if automatic else Failover.MANUAL, latency_ms))

    def finish(self, name: str, *, segments: tuple[Segment, ...] = (), domains: tuple[str, ...] = ()) -> Twin:
        graph = SignalGraph((component.device for component in self.components), self.ports, self.hops, segments)
        pins = tuple(Conversion(key, graph.hop_binding(key)) for key in self.convert)
        return Twin(name, tuple(self.components), tuple(self.ports), tuple(self.hops), tuple(self.services),
                    segments, domains, pins, tuple(self.timing))


def festival() -> Twin:
    rig = _Rig()
    canvas = estimate(wall()).canvas.raster
    mode = replace(VIDEO, width=canvas.width, height=canvas.height)
    rig.device("wall", Equipment.LED_WALL, domains=("stage-feed",),
               video=VideoLimits(canvas.width, canvas.height, Fraction(60), native_raster=canvas))
    rig.device("main-server", Equipment.SERVER, domains=("playback-a",))
    rig.device("spare-server", Equipment.SERVER, domains=("playback-b",))
    rig.device("stage-clock", Equipment.SYNC_GENERATOR, domains=("stage-feed",))
    for name in ("main", "spare"):
        rig.link(name + "-wall", name + "-server", "wall", Essence.VIDEO, HDMI, mode, clock=CLOCK)
    rig.link("wall-ref", "stage-clock", "wall", Essence.SYNC, GENLOCK, Data("synthetic tri-level"), clock=CLOCK)
    rig.service("led-video", "wall", ("main-wall",), ("spare-wall",), automatic=True, requires=("wall-sync",))
    rig.service("wall-sync", "wall", ("wall-ref",), priority=0)
    return rig.finish("festival-stage", domains=("stage-feed", "playback-a", "playback-b"))


def immersive() -> Twin:
    rig = _Rig()
    rig.device("source", Equipment.SERVER)
    rig.device("west-switch", Equipment.NETWORK, fabric=140_000_000)
    rig.device("east-switch", Equipment.NETWORK, fabric=200_000_000)
    rig.device("screen", Equipment.PROJECTOR, video=SHOW_VIDEO)
    rig.device("monitor-camera", Equipment.CAMERA)
    rig.device("monitor", Equipment.CAPTURE)
    for side in ("west", "east"):
        rig.link(side + "-in", "source", side + "-switch", Essence.VIDEO, NDI, NDI_VIDEO, clock=FREE,
                 segment=side + "-ingress", rate=100_000_000)
        rig.link(side + "-out", side + "-switch", "screen", Essence.VIDEO, NDI, NDI_VIDEO, clock=FREE,
                 segment=side + "-egress", rate=100_000_000)
        rig.transfer(side + "-fabric", side + "-in", side + "-out")
    rig.link("monitor-feed", "monitor-camera", "monitor", Essence.VIDEO, NDI, NDI_VIDEO, clock=FREE,
             segment="east-egress", rate=85_000_000)
    rig.service("exhibition-video", "screen", ("west-in", "west-fabric", "west-out"),
                ("east-in", "east-fabric", "east-out"), automatic=True, priority=10)
    rig.service("record-monitor", "monitor", ("monitor-feed",), priority=0)
    segments = tuple(Segment(f"{side}-{direction}", Fraction(200_000_000), Fraction(4, 5), Fraction(10_000_000))
                     for side in ("west", "east") for direction in ("ingress", "egress"))
    return rig.finish("immersive-exhibition", segments=segments)


def mapping() -> Twin:
    rig = _Rig()
    rig.device("warp-server", Equipment.SERVER, video=replace(SHOW_VIDEO, max_processing_pixels_s=Fraction(280_000_000)))
    rig.device("tracking-camera", Equipment.CAMERA)
    rig.device("video-converter", Equipment.CONVERTER)
    for side, distance in (("left", Fraction(27, 5)), ("right", Fraction(6))):
        rig.device(side + "-projector", Equipment.PROJECTOR, video=SHOW_VIDEO,
                   throw=Throw(distance, Fraction(4), Fraction(6, 5), Fraction(3, 2)))
        rig.link(side + "-video", "warp-server", side + "-projector", Essence.VIDEO, HDMI, VIDEO, clock=FREE)
        rig.service(side + "-projection", side + "-projector", (side + "-video",), requires=("tracking",))
    rig.link("camera-coax", "tracking-camera", "video-converter", Essence.VIDEO, SDI, SDI_VIDEO, clock=FREE)
    rig.link("converted-camera", "video-converter", "warp-server", Essence.VIDEO, HDMI, VIDEO, clock=FREE)
    rig.transfer("reformat-camera", "camera-coax", "converted-camera", HopKind.CONVERSION)
    rig.timing.extend((
        HopTiming("camera-coax", LatencyStage("ingress", Fraction(1, 1000), TimingBasis.ESTIMATED, "synthetic link assumption")),
        HopTiming("reformat-camera", LatencyStage("conversion", Fraction(3, 1000), TimingBasis.RATED, "synthetic converter rating")),
        HopTiming("converted-camera", LatencyStage("egress", Fraction(1, 1000), TimingBasis.ESTIMATED, "synthetic link assumption")),
    ))
    rig.service("tracking", "warp-server", ("camera-coax", "reformat-camera", "converted-camera"), latency_ms=Fraction(8))
    return rig.finish("projection-mapping")


def venue() -> Twin:
    rig = _Rig()
    for name in ("main-audio", "spare-audio", "front-of-house"):
        rig.device(name, Equipment.AUDIO_INTERFACE, audio=AudioLimits(8, 48_000))
    rig.device("venue-clock", Equipment.SYNC_GENERATOR)
    rig.device("controller", Equipment.MIDI_CONTROLLER)
    rig.device("cue-server", Equipment.SERVER)
    for name in ("main", "spare"):
        rig.link(name + "-mix", name + "-audio", "front-of-house", Essence.AUDIO, AES67, AUDIO, clock=PTP,
                 segment="audio-rx", rate=3_000_000)
    rig.link("ptp-clock", "venue-clock", "front-of-house", Essence.SYNC, CLOCK_WIRE, Data("synthetic PTP reference"),
             clock=PTP, segment="audio-rx", rate=20_000)
    rig.link("midi-cues", "controller", "cue-server", Essence.CONTROL, MIDI, Data("synthetic cue channel 1"))
    rig.service("house-audio", "front-of-house", ("main-mix",), ("spare-mix",), requires=("audio-clock",))
    rig.service("audio-clock", "front-of-house", ("ptp-clock",))
    rig.service("operator-cues", "cue-server", ("midi-cues",))
    return rig.finish("performance-venue", segments=(Segment("audio-rx", Fraction(100_000_000), Fraction(4, 5), Fraction(0)),))


def fixture(name: str) -> Twin:
    return dict(zip(NAMES, (festival, immersive, mapping, venue), strict=True))[name]()
