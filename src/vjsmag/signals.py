"""Directed signal compatibility and reversible diagnostic reports for local rig descriptions."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date
from enum import StrEnum
from fractions import Fraction
import json

from .evidence import stable_id
from .lineage import text
from .signal_budget import BandwidthBudget, LatencyBudget, LatencyStage, TimingBasis, bandwidth_budget, latency_budget
from .signal_types import (
    Audio, ClockMethod, Connector, Data, Device, Direction, Essence, HopKind, PathHop, Port, Protocol,
    Segment, Transport, Video,
)


class SpecificationKind(StrEnum):
    STANDARD = "standard"
    MANUFACTURER = "manufacturer"
    OFFICIAL = "official_documentation"
    MEASUREMENT = "measurement"
    REPORT = "reported_behavior"


_SPEC_KINDS = frozenset({SpecificationKind.STANDARD, SpecificationKind.MANUFACTURER, SpecificationKind.OFFICIAL})


@dataclass(frozen=True, order=True)
class Reference:
    source: str
    revision: str
    locator: str

    def __post_init__(self) -> None:
        for value in (self.source, self.revision, self.locator):
            text(value)


@dataclass(frozen=True)
class Specification:
    """An independently admitted locator for exactly one complete, versioned declaration."""

    binding: str
    reference: Reference
    kind: SpecificationKind
    valid_from: date
    expires_on: date | None = None
    supports: bool = True

    def __post_init__(self) -> None:
        if len(self.binding) != 64 or any(symbol not in "0123456789abcdef" for symbol in self.binding):
            raise ValueError("invalid_specification_binding")
        if type(self.kind) is not SpecificationKind or type(self.valid_from) is not date or type(self.supports) is not bool:
            raise ValueError("invalid_specification")
        if self.expires_on is not None and (type(self.expires_on) is not date or self.expires_on <= self.valid_from):
            raise ValueError("invalid_specification_window")


class ReviewedSpecifications:
    """A trusted local host supplies the admitted evidence and current revocation snapshot."""

    def __init__(self, records: Iterable[Specification], withdrawn: Iterable[Reference] = ()) -> None:
        self.records = tuple(records)
        self.withdrawn = frozenset(withdrawn)

    def citations(self, binding: str, on: date, *, supports: bool = True) -> tuple[Reference, ...]:
        return tuple(sorted({
            spec.reference for spec in self.records
            if spec.binding == binding and spec.supports is supports and spec.kind in _SPEC_KINDS
            and spec.reference not in self.withdrawn
            and spec.valid_from <= on and (spec.expires_on is None or on < spec.expires_on)
        }))


def _encode(value: object) -> str:
    if type(value) is Fraction:
        return str(value)
    if type(value) is date:
        return value.isoformat()
    raise TypeError("invalid_declaration_value")


def _binding(name: str, *declarations: object) -> str:
    return stable_id(name, json.dumps(declarations, sort_keys=True, default=_encode, separators=(",", ":")))


class Verdict(StrEnum):
    SUPPORTED = "supported_by_cited_specifications"
    SIMULATED = "consistent_with_declared_simulation_inputs"
    INCOMPATIBLE = "incompatible"
    CONVERTER = "requires_converter"
    UNKNOWN = "unknown"
    MEASUREMENT = "requires_measurement"


@dataclass(frozen=True)
class Check:
    inspect: str
    rollback: str = "Use a read-only copy of the rig plan. Revert any proposed change to that copy."


@dataclass(frozen=True)
class Decision:
    hop: str
    verdict: Verdict
    reason: str
    inputs: tuple[str, ...]
    declaration_sha256: str
    citations: tuple[Reference, ...]
    check: Check
    budget: BandwidthBudget | None = None


@dataclass(frozen=True)
class PathDecision:
    verdict: Verdict
    hops: tuple[Decision, ...]


_IP_CONNECTORS = frozenset({Connector.RJ45, Connector.SFP, Connector.VIRTUAL})
_MIDI_MEDIA = {
    Transport.MIDI_SERIAL: frozenset({Connector.DIN5, Connector.TRS}),
    Transport.USB_MIDI: frozenset({Connector.USB}),
}

_PROTOCOL_ESSENCES = {
    Protocol.HDMI: frozenset({Essence.VIDEO, Essence.AUDIO}),
    Protocol.SDI: frozenset({Essence.VIDEO, Essence.AUDIO, Essence.ANCILLARY}),
    Protocol.DISPLAYPORT: frozenset({Essence.VIDEO, Essence.AUDIO}),
    Protocol.NDI: frozenset({Essence.VIDEO, Essence.AUDIO}),
    Protocol.ST2110: frozenset({Essence.VIDEO, Essence.AUDIO, Essence.ANCILLARY}),
    Protocol.AES67: frozenset({Essence.AUDIO}),
    Protocol.DANTE: frozenset({Essence.AUDIO}),
    Protocol.MIDI: frozenset({Essence.CONTROL}),
    Protocol.OSC: frozenset({Essence.CONTROL}),
    Protocol.LTC: frozenset({Essence.TIMECODE}),
    Protocol.MTC: frozenset({Essence.TIMECODE}),
    Protocol.PTP: frozenset({Essence.SYNC}),
    Protocol.ARTNET: frozenset({Essence.CONTROL}),
    Protocol.SACN: frozenset({Essence.CONTROL}),
    Protocol.DMX: frozenset({Essence.CONTROL}),
    Protocol.GENLOCK: frozenset({Essence.SYNC}),
}

_IP_PROTOCOLS = frozenset({Protocol.NDI, Protocol.ST2110, Protocol.AES67, Protocol.DANTE, Protocol.OSC,
                           Protocol.PTP, Protocol.ARTNET, Protocol.SACN})
_MEDIA = {
    **{protocol: {Transport.IP: _IP_CONNECTORS} for protocol in _IP_PROTOCOLS},
    Protocol.HDMI: {Transport.TMDS: frozenset({Connector.HDMI}), Transport.FRL: frozenset({Connector.HDMI})},
    Protocol.SDI: {Transport.SDI_COAX: frozenset({Connector.BNC})},
    Protocol.DISPLAYPORT: {Transport.DP_MAIN_LINK: frozenset({Connector.DISPLAYPORT})},
    Protocol.MIDI: _MIDI_MEDIA,
    Protocol.MTC: _MIDI_MEDIA,
    Protocol.LTC: {Transport.ANALOG: frozenset({Connector.BNC, Connector.XLR3, Connector.TRS})},
    Protocol.DMX: {Transport.RS485: frozenset({Connector.XLR5, Connector.XLR3, Connector.RJ45})},
    Protocol.GENLOCK: {Transport.ANALOG: frozenset({Connector.BNC})},
}
_ST2110_PROFILES = {
    "2110-20": Essence.VIDEO, "2110-22": Essence.VIDEO, "2110-30": Essence.AUDIO,
    "2110-31": Essence.AUDIO, "2110-40": Essence.ANCILLARY,
}
_CLOCK_REQUIREMENTS = {
    Protocol.GENLOCK: ClockMethod.GENLOCK, Protocol.PTP: ClockMethod.PTP,
    Protocol.ST2110: ClockMethod.PTP, Protocol.AES67: ClockMethod.PTP, Protocol.DANTE: ClockMethod.PTP,
}
_UNKNOWN_VERSIONS = {"unknown", "latest", "unverified", "unspecified", "n/a", "*"}


def _incomplete(port: Port, device: Device) -> str | None:
    if port.revision is None or port.revision.strip().casefold() in _UNKNOWN_VERSIONS:
        return "missing_protocol_revision"
    if device.firmware is None or device.firmware.strip().casefold() in _UNKNOWN_VERSIONS:
        return "missing_firmware"
    if any(value is None for value in (port.protocol, port.profile, port.connector, port.transport, port.format)):
        return "missing_signal_fields"
    if port.profile is not None and port.profile.strip().casefold() in _UNKNOWN_VERSIONS:
        return "missing_signal_fields"
    if port.essence in {Essence.VIDEO, Essence.AUDIO, Essence.SYNC} and (port.clock is None or not port.clock.described):
        return "missing_clock_detail"
    if isinstance(port.format, Video):
        if port.protocol in {Protocol.HDMI, Protocol.DISPLAYPORT} and port.format.refresh_hz is None:
            return "missing_refresh"
    if port.essence is Essence.TIMECODE and isinstance(port.format, Data) and port.format.rate is None:
        return "missing_timecode_rate"
    return None


def _port_conflict(port: Port) -> str | None:
    if port.protocol is None or port.transport is None:
        return None
    if port.essence not in _PROTOCOL_ESSENCES[port.protocol]:
        return "protocol_essence_conflict"
    if port.protocol is Protocol.ST2110 and _ST2110_PROFILES.get(port.profile or "") != port.essence:
        return "st2110_profile_unconfirmed" if port.profile not in _ST2110_PROFILES else "st2110_profile_conflict"
    if port.connector not in _MEDIA[port.protocol].get(port.transport, frozenset()):
        return "unmodeled_connector_or_transport"
    method = _CLOCK_REQUIREMENTS.get(port.protocol)
    if method and port.clock and port.clock.method is not method:
        return "protocol_clock_conflict"
    return None


def _format_mismatch(source: Port, sink: Port) -> str | None:
    left, right = source.format, sink.format
    if isinstance(left, (Video, Audio)) and isinstance(right, (Video, Audio)):
        if left.codec != right.codec:
            return "codec_mismatch"
        if left.container != right.container:
            return "container_mismatch"
    if isinstance(left, Video) and isinstance(right, Video):
        if left.fps != right.fps:
            return "frame_rate_mismatch"
        if left.refresh_hz != right.refresh_hz:
            return "refresh_mismatch"
        if (left.width, left.height, left.scan) != (right.width, right.height, right.scan):
            return "raster_mismatch"
        if left != right:
            return "color_mismatch"
    if isinstance(left, Audio) and isinstance(right, Audio) and left != right:
        return "audio_format_mismatch"
    if isinstance(left, Data) and isinstance(right, Data) and left != right:
        return "data_layout_or_rate_mismatch"
    return None


def _clock_mismatch(source: Port, sink: Port) -> str | None:
    left, right = source.clock, sink.clock
    if left == right:
        return None
    if left is None or right is None or (left.method, left.profile) != (right.method, right.profile):
        return "clock_method_or_profile_mismatch"
    if left.domain != right.domain:
        return "clock_domain_mismatch"
    return "clock_rate_mismatch"


_CHECKS = {
    "wrong_direction": "Trace the diagram arrow and confirm sender output and receiver input labels.",
    "essence_mismatch": "Trace video, audio, control, timecode and synchronization as separate paths.",
    "invalid_link_scope": "Locate both ports of the internal transfer on the same device.",
    "missing_protocol_revision": "Find the exact protocol revision in both endpoint specification records.",
    "missing_firmware": "Find a versioned equipment inventory or firmware record for both endpoint models.",
    "missing_signal_fields": "Fill in the missing connector, transport, profile or signal format from a versioned source.",
    "missing_clock_detail": "Document the reference type, clock domain and reference profile or rate.",
    "missing_refresh": "Find the requested wire refresh in the endpoint mode table.",
    "missing_timecode_rate": "Find the timecode rate and drop-frame convention in the declared data layout.",
    "protocol_essence_conflict": "Check the protocol family and signal essence against reviewed specifications.",
    "protocol_clock_conflict": "Check the required reference profile for this protocol and separate the clock path.",
    "st2110_profile_unconfirmed": "Identify the exact ST 2110 profile and its documented essence.",
    "st2110_profile_conflict": "Compare the ST 2110 profile with the declared video, audio or ancillary essence.",
    "unmodeled_connector_or_transport": "Identify the physical interface and transport from the endpoint documentation.",
    "protocol_mismatch": "Verify a converter with exact input/output protocol, firmware and mode tables.",
    "connector_or_transport_mismatch": "Verify an adapter or converter against both endpoint transports and connectors.",
    "profile_mismatch": "Compare exact endpoint profiles and find documented adaptation or a shared profile.",
    "revision_interoperability_unconfirmed": "Find version-specific interoperation documentation before relying on backward compatibility.",
    "frame_rate_mismatch": "Compare exact rational rates and review a supported common mode or frame-rate conversion.",
    "refresh_mismatch": "Compare the transmitted timing modes at the sink and source.",
    "raster_mismatch": "Confirm the common raster and scan mode or locate a specified scaler.",
    "color_mismatch": "Compare chroma, depth, range, matrix, primaries and transfer at the same raster.",
    "codec_mismatch": "Compare codec identifiers and review a decoder or transcoder for the exact mode.",
    "container_mismatch": "Compare container and elementary stream framing separately from codec.",
    "audio_format_mismatch": "Check the sample rate, width and channel layout or locate a specified audio converter.",
    "data_layout_or_rate_mismatch": "Check timecode rate and convention or control message mapping.",
    "clock_method_or_profile_mismatch": "Trace the reference method and profile for each endpoint in the clock diagram.",
    "clock_domain_mismatch": "Compare reference domains in the clock diagram and identify the intended common source.",
    "clock_rate_mismatch": "Compare rational rates on the synchronization path against the endpoint reference modes.",
    "link_medium_unconfirmed": "Identify the exact cable, lane configuration or logical path in the rig plan.",
    "uncited_endpoint": "Review source and sink mode tables for these exact models, firmware and signal fields.",
    "uncited_link": "Find a documented cable or network path rating for these exact endpoint modes.",
    "wire_rate_unconfirmed": "Find the link-encoded wire rate. Keep it separate from active picture or audio payload.",
    "wire_rate_exceeds_rating": "Compare the required and rated wire rates at the same link layer and direction.",
    "unverified_converter": "Review exact input/output modes and converter firmware in a versioned capability table.",
    "consistent_simulation_inputs": "Compare the declared modes and fixture assumptions with independently reviewed device records.",
    "unverified_passthrough": "Review the equipment's exact ingress-to-egress forwarding mode.",
    "conflicting_specifications": "Compare the cited scope and seek a correction for the conflicting specifications.",
    "specification_denies_mode": "Review the cited exclusion and locate an explicitly documented alternative mode.",
    "network_budget_missing": "From existing records, identify shared capacity, flow wire rates and competing traffic.",
    "network_congestion_hypothesis": "Check existing link utilization, egress drops, queue depth and receiver loss for matching times.",
    "network_performance_unmeasured": "Compare existing loss, jitter and queue records with the latency target under representative load.",
    "exact_specifications": "Retain the cited endpoint and path specifications with this rig decision.",
}


def _index[T](items: Iterable[T], key: Callable[[T], str]) -> dict[str, T]:
    records = tuple(items)
    index = {key(item): item for item in records}
    if len(index) != len(records):
        raise ValueError("duplicate_signal_identifier")
    return index


class SignalGraph:
    def __init__(self, devices: Iterable[Device], ports: Iterable[Port], hops: Iterable[PathHop],
                 segments: Iterable[Segment] = ()) -> None:
        self._devices = _index(devices, lambda item: item.id)
        self._ports = _index(ports, lambda item: item.id)
        self._hops = _index(hops, lambda item: item.id)
        self._segments = _index(segments, lambda item: item.id)
        for port in self._ports.values():
            if port.device not in self._devices:
                raise ValueError("unknown_port_device")
        for hop in self._hops.values():
            if hop.source not in self._ports or hop.sink not in self._ports:
                raise ValueError("unknown_hop_endpoint")
            if hop.segment is not None and hop.segment not in self._segments:
                raise ValueError("unknown_shared_segment")
            if hop.segment is not None and self._ports[hop.source].transport is not Transport.IP:
                raise ValueError("ip_segment_requires_ip_source")

    def port_binding(self, port_id: str) -> str:
        port = self._ports[port_id]
        device = self._devices[port.device]
        return _binding("av-port-v1", device.id, device.model, device.equipment, device.firmware, asdict(port))

    def hop_binding(self, hop_id: str) -> str:
        hop = self._hops[hop_id]
        return _binding("av-hop-v1", asdict(hop), self.port_binding(hop.source), self.port_binding(hop.sink))

    def lifecycle(self, device_id: str) -> tuple[str | None, date | None]:
        """Catalogue metadata. A missing EOL date remains unknown."""
        device = self._devices[device_id]
        return device.availability, device.eol_on

    def assess(self, hop_id: str, *, on: date, evidence: ReviewedSpecifications | None = None) -> Decision:
        return self._assess(hop_id, on, evidence, simulation=False, conversion_pin=None)

    def simulate_hop(self, hop_id: str, *, on: date, evidence: ReviewedSpecifications | None = None,
                     conversion_pin: str | None = None) -> Decision:
        """Check a declared mode without treating the topology as independent specification evidence."""
        return self._assess(hop_id, on, evidence, simulation=True, conversion_pin=conversion_pin)

    def _assess(self, hop_id: str, on: date, evidence: ReviewedSpecifications | None, *,
                simulation: bool, conversion_pin: str | None) -> Decision:
        if type(on) is not date:
            raise ValueError("assessment_date_required")
        hop = self._hops[hop_id]
        source, sink = self._ports[hop.source], self._ports[hop.sink]
        citations: tuple[Reference, ...] = ()
        binding = self.hop_binding(hop_id)
        inputs: tuple[str, ...] = (f"ports/{source.id}", f"ports/{sink.id}", f"devices/{source.device}",
                                   f"devices/{sink.device}", f"hops/{hop.id}")
        if hop.segment:
            inputs += (f"segments/{hop.segment}",)

        def result(verdict: Verdict, reason: str, budget: BandwidthBudget | None = None) -> Decision:
            return Decision(hop.id, verdict, reason, inputs, binding, citations, Check(_CHECKS[reason]), budget)

        subjects = (self.port_binding(source.id), self.port_binding(sink.id), binding)
        positive = tuple(evidence.citations(item, on) if evidence else () for item in subjects)
        negative = tuple(evidence.citations(item, on, supports=False) if evidence else () for item in subjects)
        citations = tuple(sorted({ref for observations in positive + negative for ref in observations}))
        endpoint_refs, hop_refs = positive[:2], positive[2]
        direct = hop.kind is HopKind.LINK
        directions = (Direction.OUT, Direction.IN) if direct else (Direction.IN, Direction.OUT)
        if (source.direction, sink.direction) != directions:
            return result(Verdict.INCOMPATIBLE, "wrong_direction")
        if not direct and source.device != sink.device:
            return result(Verdict.INCOMPATIBLE, "invalid_link_scope")
        if source.essence is not sink.essence:
            return result(Verdict.INCOMPATIBLE, "essence_mismatch")
        for port in (source, sink):
            missing = _incomplete(port, self._devices[port.device])
            if missing:
                return result(Verdict.UNKNOWN, missing)
            conflict = _port_conflict(port)
            if conflict:
                verdict = Verdict.UNKNOWN if conflict in {"st2110_profile_unconfirmed", "unmodeled_connector_or_transport"} else Verdict.INCOMPATIBLE
                return result(verdict, conflict)
        if any(negative):
            if any(affirmed and denied for affirmed, denied in zip(positive, negative, strict=True)):
                return result(Verdict.UNKNOWN, "conflicting_specifications")
            return result(Verdict.INCOMPATIBLE, "specification_denies_mode")
        if hop.kind is not HopKind.CONVERSION:
            mismatch = self._mismatch(source, sink)
            if mismatch:
                return result(*mismatch)
        if not direct:
            if simulation:
                if hop.kind is HopKind.CONVERSION and conversion_pin != binding and not (all(endpoint_refs) and hop_refs):
                    return result(Verdict.UNKNOWN, "unverified_converter")
                return result(Verdict.SIMULATED, "consistent_simulation_inputs")
            if not all(endpoint_refs) or not hop_refs:
                reason = "unverified_converter" if hop.kind is HopKind.CONVERSION else "unverified_passthrough"
                return result(Verdict.UNKNOWN, reason)
            return result(Verdict.SUPPORTED, "exact_specifications")
        if not hop.medium:
            return result(Verdict.UNKNOWN, "link_medium_unconfirmed")
        if not simulation and not all(endpoint_refs):
            return result(Verdict.UNKNOWN, "uncited_endpoint")
        if not simulation and not hop_refs:
            return result(Verdict.UNKNOWN, "uncited_link")
        if hop.capacity_wire_bit_s is not None:
            if hop.wire_bit_s is None:
                return result(Verdict.UNKNOWN, "wire_rate_unconfirmed")
            if hop.wire_bit_s > hop.capacity_wire_bit_s:
                return result(Verdict.INCOMPATIBLE, "wire_rate_exceeds_rating")
        if simulation:
            # Only the twin knows which traffic is active after a change of routes.
            return result(Verdict.SIMULATED, "consistent_simulation_inputs")
        if source.transport is Transport.IP:
            network_reason, budget = self._network(hop)
            if network_reason:
                return result(Verdict.MEASUREMENT, network_reason, budget)
            return result(Verdict.SUPPORTED, "exact_specifications", budget)
        return result(Verdict.SUPPORTED, "exact_specifications")

    @staticmethod
    def _mismatch(source: Port, sink: Port) -> tuple[Verdict, str] | None:
        if source.protocol != sink.protocol:
            return Verdict.CONVERTER, "protocol_mismatch"
        if (source.connector, source.transport) != (sink.connector, sink.transport):
            return Verdict.CONVERTER, "connector_or_transport_mismatch"
        if source.revision != sink.revision:
            return Verdict.UNKNOWN, "revision_interoperability_unconfirmed"
        if source.profile != sink.profile:
            return Verdict.CONVERTER, "profile_mismatch"
        clock_conflict = _clock_mismatch(source, sink)
        if clock_conflict:
            return Verdict.INCOMPATIBLE, clock_conflict
        format_conflict = _format_mismatch(source, sink)
        if format_conflict:
            return Verdict.CONVERTER, format_conflict
        return None

    def _network(self, hop: PathHop) -> tuple[str | None, BandwidthBudget | None]:
        if hop.segment is None:
            return "network_budget_missing", None
        segment = self._segments[hop.segment]
        flows = tuple(item.wire_bit_s for item in sorted(self._hops.values(), key=lambda item: item.id)
                      if item.segment == segment.id)
        if any(flow is None for flow in flows):
            return "network_budget_missing", None
        budget = bandwidth_budget(tuple(flow for flow in flows if flow is not None), segment.capacity_wire_bit_s,
                                  segment.target_fraction, segment.background_wire_bit_s)
        if budget.remaining_to_target_bit_s is None:
            return "network_budget_missing", budget
        if budget.remaining_to_target_bit_s < 0:
            return "network_congestion_hypothesis", budget
        if segment.performance_required:
            return "network_performance_unmeasured", budget
        return None, budget

    def _route(self, hops: tuple[str, ...]) -> tuple[PathHop, ...]:
        if not hops or len(set(hops)) != len(hops):
            raise ValueError("unique_path_hops_required")
        route = tuple(self._hops[item] for item in hops)
        if any(left.sink != right.source for left, right in zip(route, route[1:])):
            raise ValueError("disconnected_signal_path")
        path_ports = (route[0].source, *(hop.sink for hop in route))
        if len(set(path_ports)) != len(path_ports):
            raise ValueError("cyclic_signal_path")
        return route

    def path(self, hops: tuple[str, ...], *, on: date, evidence: ReviewedSpecifications | None = None) -> PathDecision:
        decisions = tuple(self.assess(hop.id, on=on, evidence=evidence) for hop in self._route(hops))
        order = (Verdict.INCOMPATIBLE, Verdict.CONVERTER, Verdict.UNKNOWN, Verdict.MEASUREMENT, Verdict.SUPPORTED)
        return PathDecision(min((decision.verdict for decision in decisions), key=order.index), decisions)

    def path_latency(self, hops: tuple[str, ...], stages_by_hop: Mapping[str, LatencyStage], *,
                     limit_ms: Fraction | int) -> LatencyBudget:
        route = self._route(hops)
        if stages_by_hop.keys() - set(hops):
            raise ValueError("latency_stage_outside_path")
        stages = []
        for hop in route:
            stage = stages_by_hop.get(hop.id)
            if stage is None:
                stages.append(LatencyStage(hop.id, None, TimingBasis.ESTIMATED, f"No timing record for {hop.id}."))
            else:
                stages.append(replace(stage, label=f"{hop.id}: {stage.label}"))
        return latency_budget(tuple(stages), limit_ms)
