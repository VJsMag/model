"""Compare visible candidates to independently admitted terminal declarations."""

from collections import Counter
from dataclasses import asdict, dataclass

from .decision_journal import WorkstationEvidence
from .diagram_types import Node, Stroke, supported_label
from .lineage import SourceKind, text
from .signal_types import Connector, Direction, Essence, Port, Protocol, Transport
from .signals import port_interface_conflict
from .workstation_files import digest_value, keys

_AUTHORITY = frozenset({SourceKind.STANDARD, SourceKind.MANUFACTURER, SourceKind.OFFICIAL_DOCUMENTATION})
_UNKNOWN = frozenset({"unknown", "latest", "unverified", "unspecified", "n/a", "*"})


@dataclass(frozen=True)
class Terminal:
    visible_label: str
    model: str
    firmware: str
    port_name: str
    direction: Direction
    protocol: Protocol
    revision: str
    essence: Essence
    connector: Connector
    transport: Transport
    binding: str

    def __post_init__(self) -> None:
        for value in (self.visible_label, self.model, self.firmware, self.port_name, self.revision):
            text(value, limit=96)
            if value.strip().casefold() in _UNKNOWN:
                raise ValueError("verified_terminal_requires_exact_pin")
        if not supported_label(self.visible_label):
            raise ValueError("invalid_terminal_label")
        for value, cls in ((self.direction, Direction), (self.protocol, Protocol), (self.essence, Essence),
                           (self.connector, Connector), (self.transport, Transport)):
            if type(value) is not cls:
                raise ValueError("invalid_diagram_terminal_type")
        digest_value(self.binding)

    def to_port(self) -> Port:
        return Port(self.port_name, self.model, self.direction, self.essence, self.protocol,
                    self.revision, None, self.connector, self.transport, None)

    def claim(self) -> str:
        return (f"Diagram terminal {self.visible_label} is {self.model} firmware {self.firmware}, "
                f"port {self.port_name} direction {self.direction}, protocol {self.protocol} revision {self.revision}, "
                f"essence {self.essence}, connector {self.connector}, transport {self.transport}.")


def parse_catalog(raw: object) -> tuple[Terminal, ...]:
    if type(raw) is not list or len(raw) > 80:
        raise ValueError("diagram_catalog_limit")
    profiles = []
    for item in raw:
        row = keys(item, "visible_label model firmware port_name direction protocol revision essence connector transport binding")
        profiles.append(Terminal(row["visible_label"], row["model"], row["firmware"], row["port_name"],
                                 Direction(row["direction"]), Protocol(row["protocol"]), row["revision"],
                                 Essence(row["essence"]), Connector(row["connector"]), Transport(row["transport"]),
                                 row["binding"]))
    if len({profile.binding for profile in profiles}) != len(profiles):
        raise ValueError("duplicate_terminal_binding")
    return tuple(profiles)


def validate_strokes(nodes: tuple[Node, ...], strokes: tuple[Stroke, ...], catalog: tuple[Terminal, ...],
                     approved: tuple[WorkstationEvidence, ...], *, diagram_source_id: str | None) -> list[dict]:
    by_node = {node.id: node for node in nodes}
    by_binding = {item.binding_id: item for item in approved}
    verified: dict[str, list[Terminal]] = {}
    for terminal in catalog:
        record = by_binding.get(terminal.binding)
        if (record is not None and record.statement == terminal.claim() and record.version == terminal.firmware
                and record.citation.authority in _AUTHORITY and record.citation.source.id != diagram_source_id):
            verified.setdefault(terminal.visible_label, []).append(terminal)
    labels = [node.label for node in nodes]
    contacts = Counter(contact.node for wire in strokes for contact in wire.contacts)
    report: list[dict] = []
    for stroke in strokes:
        if stroke.source is None or stroke.sink is None:
            continue
        a, b = by_node[stroke.source], by_node[stroke.sink]
        terminals = [verified.get(node.label, []) if node.label is not None and labels.count(node.label) == 1 and contacts[node.id] == 1
                     else [] for node in (a, b)]
        if any(len(choices) != 1 for choices in terminals):
            report.append({"stroke": stroke.id, "status": "insufficient_reviewed_terminal_evidence",
                           "citations": []})
            continue
        sender, receiver = (choices[0] for choices in terminals)
        reason = _conflict(sender, receiver)
        report.append({"stroke": stroke.id, "status": "conflict" if reason else "declared_interfaces_consistent",
                       "reason": reason, "terminal_bindings": [sender.binding, receiver.binding],
                       "terminal_pins": [asdict(sender), asdict(receiver)],
                       "citations": [asdict(by_binding[item.binding].citation) for item in (sender, receiver)]})
    return report


def _conflict(a: Terminal, b: Terminal) -> str | None:
    if (a.direction, b.direction) != (Direction.OUT, Direction.IN):
        return "visible_arrow_conflicts_with_reviewed_direction"
    conflict = port_interface_conflict(a.to_port()) or port_interface_conflict(b.to_port())
    if conflict:
        return conflict
    if a.essence != b.essence:
        return "essence_mismatch"
    if a.protocol != b.protocol:
        return "protocol_mismatch"
    if a.revision != b.revision:
        return "revision_interoperability_unconfirmed"
    if (a.transport, a.connector) != (b.transport, b.connector):
        return "connector_or_transport_mismatch"
    return None
