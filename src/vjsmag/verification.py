"""A two-pass verifier over current, reviewed workstation evidence."""

from dataclasses import dataclass
from fractions import Fraction
import json
import sqlite3
from time import monotonic
from typing import ContextManager, Protocol

from .decision_journal import DecisionJournal, WorkstationEvidence
from .lineage import SourceKind
from .rights import RightsScope, Use
from .signal_budget import packetized
from .signal_types import Protocol as SignalProtocol
from .verification_plan import compile_request, ordered
from .verification_types import (
    Decision, EvidenceKey, Finding, Operation, Plan, Quantity, Report, Request, Step, Unit, Value,
    identifier, parse_value,
)
from .workstation_files import digest_value, keys, unique

TECHNICAL = frozenset({SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.MANUFACTURER,
                       SourceKind.STANDARD, SourceKind.REPRODUCED_TEST})
PRIMARY = frozenset({SourceKind.ARTIST, SourceKind.EVENT, SourceKind.INTERVIEW, SourceKind.OFFICIAL_DOCUMENTATION})
QUANTITIES = {"ndi-payload", "aes67-payload", "link-capacity"}
TECHNICAL_FIELDS = QUANTITIES | {"output-mode", "input-mode", "output-clock", "input-clock"}
EDITORIAL_FIELDS = {"reported-premise", "independent-check"}
FIELDS = TECHNICAL_FIELDS | EDITORIAL_FIELDS | {"artist-credit"}


@dataclass(frozen=True)
class Binding:
    key: EvidenceKey
    evidence_id: str

    def __post_init__(self) -> None:
        digest_value(self.evidence_id)
        if self.key.field not in FIELDS:
            raise ValueError("unknown_evidence_field")


class EvidenceSource(Protocol):
    def open(self, ids: tuple[str, ...]) -> ContextManager[tuple[WorkstationEvidence, ...]]: ...


@dataclass(frozen=True)
class JournalSource:
    journal: DecisionJournal
    index: RightsScope
    view: RightsScope

    def __post_init__(self) -> None:
        if (self.index.use is not Use.INDEX or self.view.use is not Use.VIEW
                or (self.index.territory, self.index.platform, self.index.purpose, self.index.article_ref)
                != (self.view.territory, self.view.platform, self.view.purpose, self.view.article_ref)):
            raise ValueError("mixed_verification_scopes")

    def open(self, ids: tuple[str, ...]) -> ContextManager[tuple[WorkstationEvidence, ...]]:
        return self.journal.workstation_evidence(ids, (self.index, self.view))


ERRORS = frozenset({
    "candidate_limit", "circular_reasoning", "contradictory_evidence", "contradictory_results", "duplicate_assumption",
    "duplicate_plan_id", "evidence_changed", "execution_limit", "invalid_conclusions", "invalid_dependencies",
    "invalid_evidence_scope", "invalid_quantity", "invalid_quantity_literal", "invalid_step_payload", "invalid_units",
    "insufficient_evidence", "missing_dependency", "plan_limit", "request_limit_or_duplicate_goal", "unused_step",
    "unsupported_assumption", "unsupported_premise", "nonindependent_sources",
    "evidence_unavailable",
})


def _failure(exc: ValueError, phase: str, step: str | None = None, passes: int = 0) -> Report:
    code = str(exc) if str(exc) in ERRORS else "invalid_or_unavailable_input"
    return Report("abstain", Decision("abstain", code, phase, step), verification_passes=passes)


def _quantity(value: Value, unit: Unit, *, positive: bool = False) -> Fraction:
    if type(value) is not Quantity or value.unit is not unit:
        raise ValueError("invalid_units")
    if positive and not value.magnitude:
        raise ValueError("unsupported_assumption")
    return value.magnitude


def _statement(key: EvidenceKey, item: WorkstationEvidence) -> Value:
    if item.version != key.revision:
        raise ValueError("insufficient_evidence")
    if key.field in TECHNICAL_FIELDS:
        authorities = TECHNICAL
    elif key.field == "independent-check":
        authorities = frozenset({SourceKind.REPRODUCED_TEST, SourceKind.ACADEMIC, SourceKind.INTERVIEW})
    else:
        authorities = PRIMARY
    if item.citation.authority not in authorities:
        raise ValueError("insufficient_evidence")
    raw = keys(json.loads(item.statement, object_pairs_hook=unique), "subject field value")
    if (raw["subject"], raw["field"]) != (key.subject, key.field):
        raise ValueError("invalid_evidence_scope")
    value = parse_value(raw["value"])
    if key.field in QUANTITIES:
        _quantity(value, Unit.BIT_RATE, positive=key.field == "link-capacity")
    elif not isinstance(value, str):
        raise ValueError("invalid_units")
    elif key.field.endswith("-mode") and value != "unknown":
        protocol, separator, profile = value.partition("/")
        if not separator:
            raise ValueError("invalid_evidence_scope")
        try:
            SignalProtocol(protocol)
        except ValueError:
            raise ValueError("invalid_evidence_scope") from None
        identifier(profile)
    elif key.field.endswith("-clock"):
        identifier(value)
    elif key.field == "artist-credit" and value.strip().casefold() in {"unknown", "unattributed", "unverified"}:
        raise ValueError("insufficient_evidence")
    if key.field in EDITORIAL_FIELDS and value not in {"confirmed", "refuted", "pending"}:
        raise ValueError("unsupported_premise")
    return value


def _gather(step: Step, candidates: tuple[str, ...], current: dict[str, WorkstationEvidence]) -> Finding:
    key = step.evidence
    if key is None or not candidates or any(ident not in current for ident in candidates):
        raise ValueError("insufficient_evidence")
    records = tuple(current[ident] for ident in candidates)
    values = tuple(_statement(key, item) for item in records)
    if len(set(values)) != 1:
        raise ValueError("contradictory_evidence")
    citations = tuple(dict.fromkeys(item.citation for item in records))
    if key.field == "artist-credit" and (
        len({cite.source.series for cite in citations}) < 2 or len({cite.snapshot_sha256 for cite in citations}) < 2
    ):
        raise ValueError("nonindependent_sources")
    return Finding(step.id, step.operation, (), values[0], citations)


def _text(value: Value) -> str:
    if not isinstance(value, str):
        raise ValueError("invalid_units")
    return value


def _calculate(operation: Operation, inputs: tuple[Finding, ...]) -> Value:
    values = tuple(item.value for item in inputs)
    if operation is Operation.PACKET_RATE:
        rate = _quantity(values[0], Unit.BIT_RATE)
        payload, overhead = (_quantity(item, Unit.BYTE) for item in values[1:])
        if payload.denominator != 1 or overhead.denominator != 1 or not 1 <= payload <= 65_535 or not 0 <= overhead <= 65_535:
            raise ValueError("unsupported_assumption")
        return Quantity(packetized(rate, int(payload), int(overhead)).value, Unit.BIT_RATE)
    if operation in {Operation.ADD_RATE, Operation.CAPACITY}:
        left, right = (_quantity(item, Unit.BIT_RATE) for item in values)
        if operation is Operation.ADD_RATE:
            return Quantity(left + right, Unit.BIT_RATE)
        return "within-declared-capacity" if left <= right else "exceeds-declared-capacity"
    if operation in {Operation.WIDTH, Operation.HEIGHT}:
        distance = _quantity(values[0], Unit.METRE, positive=True)
        ratio = _quantity(values[1], Unit.RATIO, positive=True)
        return Quantity(distance / ratio, Unit.METRE)
    if operation is Operation.MATCH_PATH:
        output_mode, input_mode, output_clock, input_clock = (_text(item) for item in values)
        if "unknown" in {output_mode, input_mode, output_clock, input_clock}:
            raise ValueError("insufficient_evidence")
        return "compatible-for-declared-mode" if output_mode == input_mode and output_clock == input_clock else "mode-or-clock-mismatch"
    if operation is Operation.CORROBORATE:
        premise, review = inputs
        premise_sources = {citation.source.series for citation in premise.citations}
        review_sources = {citation.source.series for citation in review.citations}
        if (not premise_sources or not review_sources or premise_sources & review_sources
                or {cite.snapshot_sha256 for cite in premise.citations} & {cite.snapshot_sha256 for cite in review.citations}):
            raise ValueError("nonindependent_sources")
        if "pending" in values:
            raise ValueError("unsupported_premise")
        if len(set(values)) != 1:
            raise ValueError("contradictory_results")
        return "corroborated" if values[0] == "confirmed" else "refuted"
    raise ValueError("invalid_step_payload")


def _tool(step: Step, rows: dict[str, Finding]) -> Finding:
    inputs = tuple(rows[key] for key in step.requires)
    citations = tuple(dict.fromkeys(cite for value in inputs for cite in value.citations))
    assumptions = tuple(dict.fromkeys(item for value in inputs for item in value.assumptions))
    return Finding(step.id, step.operation, step.requires, _calculate(step.operation, inputs), citations, assumptions)


def _check_arithmetic(step: Step, rows: dict[str, Finding]) -> None:
    """Check independent identities on computations before they can feed later steps."""
    args = tuple(rows[name].value for name in step.requires)
    value = rows[step.id].value
    if step.operation is Operation.PACKET_RATE:
        rate = _quantity(args[0], Unit.BIT_RATE)
        payload, overhead = (_quantity(item, Unit.BYTE) for item in args[1:])
        if _quantity(value, Unit.BIT_RATE) * payload != rate * (payload + overhead):
            raise ValueError("contradictory_results")
    elif step.operation in {Operation.WIDTH, Operation.HEIGHT}:
        if _quantity(value, Unit.METRE) * _quantity(args[1], Unit.RATIO) != _quantity(args[0], Unit.METRE):
            raise ValueError("contradictory_results")
    elif step.operation is Operation.ADD_RATE:
        if _quantity(value, Unit.BIT_RATE) - _quantity(args[0], Unit.BIT_RATE) != _quantity(args[1], Unit.BIT_RATE):
            raise ValueError("contradictory_results")


@dataclass(frozen=True)
class Verifier:
    bindings: tuple[Binding, ...]
    evidence: EvidenceSource

    def __post_init__(self) -> None:
        if len(self.bindings) > 4000 or len({item.evidence_id for item in self.bindings}) != len(self.bindings):
            raise ValueError("invalid_verification_catalog")

    def answer(self, request: Request) -> Report:
        try:
            plan = compile_request(request)
        except ValueError as exc:
            return _failure(exc, "decompose")
        return self.verify(plan)

    def verify(self, plan: Plan) -> Report:
        phase, step_id, passes = "validate_plan", None, 0
        deadline = monotonic() + 4
        try:
            sequence = ordered(plan)
            wanted = {step.evidence for step in sequence if step.evidence is not None}
            grouped: dict[EvidenceKey, list[str]] = {}
            for entry in self.bindings:
                if entry.key in wanted:
                    grouped.setdefault(entry.key, []).append(entry.evidence_id)
            identifiers = tuple(sorted(item for labels in grouped.values() for item in labels))
            if len(identifiers) > 24 or any(len(group) > 6 for group in grouped.values()):
                raise ValueError("candidate_limit")
            assumptions = {item.id: item for item in plan.assumptions}

            def execute(snapshot: tuple[WorkstationEvidence, ...], checking: bool) -> dict[str, Finding]:
                nonlocal step_id
                current = {item.binding_id: item for item in snapshot}
                results: dict[str, Finding] = {}
                for step in sequence:
                    step_id = step.id
                    if monotonic() >= deadline:
                        raise ValueError("execution_limit")
                    if step.evidence is not None:
                        results[step.id] = _gather(step, tuple(grouped.get(step.evidence, ())), current)
                    elif step.assumption is not None:
                        assumption = assumptions[step.assumption]
                        results[step.id] = Finding(step.id, step.operation, (), assumption.value,
                                                   assumptions=(assumption.id,))
                    else:
                        results[step.id] = _tool(step, results)
                        _check_arithmetic(step, results)
                    if checking and results[step.id] != first[step.id]:
                        raise ValueError("contradictory_results")
                return results

            phase = "gather_and_execute"
            with self.evidence.open(identifiers) as snapshot:
                first = execute(snapshot, False)
            passes = 1
            phase, step_id = "final_verification", None
            with self.evidence.open(identifiers) as current:
                if current != snapshot:
                    raise ValueError("evidence_changed")
                checked = execute(current, True)
                passes = 2
                if monotonic() >= deadline:
                    raise ValueError("execution_limit")
                results = tuple(checked[name] for name in plan.conclusions)
                # No factual conclusion may emerge from an assumption-only pass.
                if any(not item.citations and not item.assumptions for item in results):
                    raise ValueError("insufficient_evidence")
                return Report("verified_candidate", Decision("verified_candidate", "checks_passed", phase),
                              results, tuple(checked.values()), plan.assumptions, passes)
        except ValueError as exc:
            return _failure(exc, phase, step_id, passes)
        except (OSError, sqlite3.Error):
            return _failure(ValueError("evidence_unavailable"), phase, step_id, passes)
