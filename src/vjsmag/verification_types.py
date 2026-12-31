"""Typed inputs and auditable output records for bounded local verification."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
import re
from typing import Any

from .decision_journal import Citation
from .workstation_files import keys, scalar


def identifier(value: Any) -> str:
    if type(value) is not str or re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,95}", value) is None:
        raise ValueError("invalid_verification_identifier")
    return value


class Unit(StrEnum):
    BIT_RATE = "bit/s"
    BYTE = "B"
    METRE = "m"
    RATIO = "1"


@dataclass(frozen=True)
class Quantity:
    magnitude: Fraction
    unit: Unit

    def __post_init__(self) -> None:
        if (type(self.magnitude) is not Fraction or type(self.unit) is not Unit
                or not 0 <= self.magnitude <= 10**15
                or self.magnitude.numerator >= 10**24 or self.magnitude.denominator > 10**12):
            raise ValueError("invalid_quantity")

    @classmethod
    def parse(cls, raw: Any) -> "Quantity":
        data = keys(raw, "value unit")
        value = data["value"]
        if type(value) is not str or re.fullmatch(r"[0-9]{1,24}(?:\.[0-9]{1,9}|/[1-9][0-9]{0,12})?", value) is None:
            raise ValueError("invalid_quantity_literal")
        return cls(Fraction(value), Unit(data["unit"]))


type Value = Quantity | str


def wire(value: Value) -> dict[str, str] | str:
    return {"value": str(value.magnitude), "unit": value.unit.value} if isinstance(value, Quantity) else value


def parse_value(raw: Any) -> Value:
    if type(raw) is dict:
        return Quantity.parse(raw)
    return scalar(raw, limit=256)


@dataclass(frozen=True, order=True)
class EvidenceKey:
    subject: str
    revision: str
    field: str

    def __post_init__(self) -> None:
        identifier(self.subject)
        scalar(self.revision, limit=64)
        identifier(self.field)


class Parameter(StrEnum):
    DISTANCE = "distance"
    THROW_RATIO = "throw_ratio"
    ASPECT = "aspect"
    NDI_PAYLOAD = "ndi_packet_payload"
    NDI_OVERHEAD = "ndi_packet_overhead"
    AES67_PAYLOAD = "aes67_packet_payload"
    AES67_OVERHEAD = "aes67_packet_overhead"


@dataclass(frozen=True)
class Assumption:
    id: str
    parameter: Parameter
    value: Quantity

    def __post_init__(self) -> None:
        identifier(self.id)
        if type(self.parameter) is not Parameter or type(self.value) is not Quantity:
            raise ValueError("invalid_assumption")


class Kind(StrEnum):
    NETWORK = "network"
    PROJECTION = "projection"
    COMPATIBILITY = "compatibility"
    ATTRIBUTION = "attribution"
    INVESTIGATION = "investigation"


@dataclass(frozen=True)
class Goal:
    id: str
    kind: Kind
    evidence: tuple[EvidenceKey, ...] = ()
    assumptions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        identifier(self.id)
        if type(self.kind) is not Kind:
            raise ValueError("invalid_goal")


@dataclass(frozen=True)
class Request:
    goals: tuple[Goal, ...]
    assumptions: tuple[Assumption, ...] = ()


class Operation(StrEnum):
    EVIDENCE = "reviewed_evidence"
    GIVEN = "scenario_assumption"
    PACKET_RATE = "packet_rate"
    ADD_RATE = "combined_rate"
    CAPACITY = "declared_capacity_check"
    WIDTH = "projection_width"
    HEIGHT = "projection_height"
    MATCH_PATH = "declared_path_compatibility"
    CORROBORATE = "editorial_corroboration"


@dataclass(frozen=True)
class Step:
    id: str
    operation: Operation
    requires: tuple[str, ...] = ()
    evidence: EvidenceKey | None = None
    assumption: str | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        if type(self.operation) is not Operation:
            raise ValueError("invalid_step_operation")


@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]
    conclusions: tuple[str, ...]
    assumptions: tuple[Assumption, ...]


@dataclass(frozen=True)
class Finding:
    step: str
    operation: Operation
    depends_on: tuple[str, ...]
    value: Value
    citations: tuple[Citation, ...] = ()
    assumptions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    status: str
    code: str
    phase: str
    step: str | None = None


@dataclass(frozen=True)
class Report:
    status: str
    decision: Decision
    conclusions: tuple[Finding, ...] = ()
    intermediate: tuple[Finding, ...] = ()
    assumptions: tuple[Assumption, ...] = ()
    verification_passes: int = 0


def parse_request(raw: Any) -> Request:
    body = keys(raw, "goals assumptions")
    if type(body["goals"]) is not list or type(body["assumptions"]) is not list:
        raise ValueError("invalid_request_shape")
    if not 1 <= len(body["goals"]) <= 4 or len(body["assumptions"]) > 12:
        raise ValueError("request_limit")
    goals = []
    for item in body["goals"]:
        data = keys(item, "id kind evidence assumptions")
        if (type(data["evidence"]) is not list or len(data["evidence"]) > 4
                or type(data["assumptions"]) is not list or len(data["assumptions"]) > 4):
            raise ValueError("invalid_goal_shape")
        goals.append(Goal(identifier(data["id"]), Kind(data["kind"]),
                          tuple(EvidenceKey(**keys(row, "subject revision field")) for row in data["evidence"]),
                          tuple(identifier(entry) for entry in data["assumptions"])))
    assumptions = []
    for item in body["assumptions"]:
        item = keys(item, "id parameter value")
        assumptions.append(Assumption(identifier(item["id"]), Parameter(item["parameter"]), Quantity.parse(item["value"])))
    return Request(tuple(goals), tuple(assumptions))
