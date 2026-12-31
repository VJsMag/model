"""Versioned tutorial contracts and deterministic rehearsal state transitions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date
from enum import IntEnum, StrEnum
from fractions import Fraction
import json
import re

from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, Locator, RevisionKey, text
from .signal_types import Essence, Protocol
from .software import Environment, ReleaseKey, identifier


def exact(value: str) -> None:
    text(value, limit=128)
    if value.strip().casefold() in {"any", "latest", "unknown", "unspecified", "*", "n/a"}:
        raise ValueError("exact_dependency_required")


def unique(values: tuple[str, ...]) -> None:
    if len(set(values)) != len(values):
        raise ValueError("duplicate_tutorial_identifier")


def day(value: date | None) -> None:
    if value is not None and type(value) is not date:
        raise ValueError("invalid_tutorial_date")


def digest(value: str) -> None:
    if type(value) is not str or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("invalid_dependency_digest")


def canonical(record: object) -> str:
    def encode(value: object) -> str:
        if type(value) is date:
            return value.isoformat()
        raise TypeError("invalid_tutorial_value")

    return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=encode, allow_nan=False)


class Category(StrEnum):
    ROUTING = "routing"
    CAPTURE = "capture"
    MAPPING = "mapping"
    NETWORKING = "networking"
    SYNC = "sync"
    SHADERS = "shaders"
    EFFECTS = "effects"
    GENERATIVE = "generative_visuals"
    OPTIMIZATION = "optimization"
    CHANGEOVER = "venue_changeover"
    PLAYBACK = "playback"


class Level(StrEnum):
    INTRODUCTORY = "introductory"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


class ReviewWindow(IntEnum):
    FAST = 90
    STANDARD = 180


@dataclass(frozen=True)
class SoftwarePin:
    slot: str
    release: ReleaseKey
    environment: Environment

    def __post_init__(self) -> None:
        identifier(self.slot)
        if type(self.release) is not ReleaseKey or type(self.environment) is not Environment:
            raise ValueError("typed_software_dependency_required")
        exact(self.release.version)


@dataclass(frozen=True)
class HardwarePin:
    slot: str
    manufacturer: str
    model: str
    revision: str
    firmware: str

    def __post_init__(self) -> None:
        identifier(self.slot)
        for field in (self.manufacturer, self.model, self.revision, self.firmware):
            exact(field)


@dataclass(frozen=True)
class Rig:
    software: tuple[SoftwarePin, ...]
    hardware: tuple[HardwarePin, ...]

    def __post_init__(self) -> None:
        if (not self.software or not self.hardware or len(self.software) > 16 or len(self.hardware) > 16
                or any(type(value) is not SoftwarePin for value in self.software)
                or any(type(value) is not HardwarePin for value in self.hardware)):
            raise ValueError("exact_software_and_hardware_required")
        pins: tuple[SoftwarePin | HardwarePin, ...] = (*self.software, *self.hardware)
        unique(tuple(item.slot for item in pins))
        object.__setattr__(self, "software", tuple(sorted(self.software, key=lambda item: item.slot)))
        object.__setattr__(self, "hardware", tuple(sorted(self.hardware, key=lambda item: item.slot)))

    @property
    def fingerprint(self) -> str:
        return stable_id("tutorial-rig-v1", canonical(asdict(self)))


@dataclass(frozen=True)
class SignalLeg:
    source: str
    sink: str
    protocol: Protocol
    essence: Essence

    def __post_init__(self) -> None:
        identifier(self.source)
        identifier(self.sink)
        if type(self.protocol) is not Protocol or type(self.essence) is not Essence or self.source == self.sink:
            raise ValueError("invalid_tutorial_signal_leg")


@dataclass(frozen=True)
class SourcePin:
    key: RevisionKey
    snapshot_sha256: str
    locator: Locator

    def __post_init__(self) -> None:
        if type(self.key) is not RevisionKey or type(self.locator) is not Locator:
            raise ValueError("located_source_revision_required")
        digest(self.snapshot_sha256)


class Comparator(StrEnum):
    EQUAL = "equal"
    RATE = "exact_rate"
    ADVANCES = "counter_advances"


type Sample = bool | int | str | tuple[int, ...]


def sample(value: Sample) -> None:
    if type(value) is str:
        text(value, limit=128)
    elif type(value) is tuple:
        if not 2 <= len(value) <= 64 or any(type(item) is not int or not 0 <= item <= 2**31 for item in value):
            raise ValueError("invalid_counter_sample")
    elif type(value) is not bool and (type(value) is not int or not -(2**31) <= value <= 2**31):
        raise ValueError("invalid_tutorial_sample")


def _rate(value: Sample) -> Fraction | None:
    if type(value) is not str or not re.fullmatch(r"[0-9]{1,9}(?:/[1-9][0-9]{0,8})?", value):
        return None
    result = Fraction(value)
    return result if result > 0 else None


@dataclass(frozen=True)
class Checkpoint:
    id: str
    observation: str
    expected: Sample
    comparison: Comparator = Comparator.EQUAL

    def __post_init__(self) -> None:
        identifier(self.id)
        text(self.observation, limit=512)
        sample(self.expected)
        if type(self.comparison) is not Comparator:
            raise ValueError("invalid_checkpoint_comparison")
        if self.comparison is Comparator.RATE and _rate(self.expected) is None:
            raise ValueError("rational_rate_required")
        if self.comparison is Comparator.ADVANCES and type(self.expected) is not bool:
            raise ValueError("counter_expectation_must_be_boolean")

    def compare(self, actual: Sample | None) -> bool | None:
        if actual is None:
            return None
        if self.comparison is Comparator.RATE:
            rate = _rate(actual)
            return rate == _rate(self.expected) if rate else None
        if self.comparison is Comparator.ADVANCES:
            if type(actual) is not tuple:
                return None
            return all(before < after for before, after in zip(actual, actual[1:])) is self.expected
        return actual == self.expected if type(actual) is type(self.expected) else None


@dataclass(frozen=True)
class Prerequisite:
    description: str
    check: Checkpoint

    def __post_init__(self) -> None:
        text(self.description, limit=512)


@dataclass(frozen=True)
class Step:
    id: str
    instruction: str
    check: Checkpoint
    on_failure: str

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.on_failure)
        text(self.instruction, limit=1024)


@dataclass(frozen=True)
class Branch:
    id: str
    symptom: str
    check: Checkpoint
    on_match: str
    on_mismatch: str

    def __post_init__(self) -> None:
        for value in (self.id, self.on_match, self.on_mismatch):
            identifier(value)
        text(self.symptom, limit=512)


class RecoveryAction(StrEnum):
    HOLD = "hold_and_escalate"
    RESTORE_COPY = "restore_saved_rehearsal_copy"
    APPROVED_BACKUP = "return_to_preapproved_rehearsal_backup"


@dataclass(frozen=True)
class Recovery:
    id: str
    action: RecoveryAction
    procedure: str
    check: Checkpoint

    def __post_init__(self) -> None:
        identifier(self.id)
        text(self.procedure, limit=1024)
        if type(self.action) is not RecoveryAction:
            raise ValueError("invalid_recovery_action")


@dataclass(frozen=True, kw_only=True)
class Tutorial:
    id: str
    revision: str
    previous: str | None = None
    title: str
    category: Category
    audience: str
    level: Level
    rig: Rig
    signal_path: tuple[SignalLeg, ...]
    prerequisites: tuple[Prerequisite, ...]
    steps: tuple[Step, ...]
    branches: tuple[Branch, ...]
    recovery: tuple[Recovery, ...]
    default_recovery: str
    sources: tuple[SourcePin, ...]
    written_on: date
    verified_on: date | None
    verifier: str | None
    review_window: ReviewWindow

    def __post_init__(self) -> None:
        for value in (self.id, self.revision, self.default_recovery):
            identifier(value)
        if self.previous is not None:
            identifier(self.previous)
        for value in (self.title, self.audience):
            text(value, limit=256)
        if (type(self.category) is not Category or type(self.level) is not Level or type(self.rig) is not Rig
                or type(self.review_window) is not ReviewWindow or self.previous == self.revision):
            raise ValueError("invalid_tutorial_metadata")
        day(self.written_on)
        day(self.verified_on)
        if (type(self.written_on) is not date or (self.verified_on is None) != (self.verifier is None)
                or self.verified_on is not None and self.verified_on < self.written_on):
            raise ValueError("invalid_tutorial_verification")
        if self.verifier is not None:
            text(self.verifier, limit=128)
        if any(not items or len(items) > 32 for items in (
            self.prerequisites, self.steps, self.branches, self.recovery, self.sources, self.signal_path,
        )):
            raise ValueError("tutorial_sections_required")
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("duplicate_tutorial_source")
        object.__setattr__(self, "sources", tuple(sorted(self.sources, key=lambda pin: canonical(asdict(pin)))))
        pins: tuple[SoftwarePin | HardwarePin, ...] = (*self.rig.software, *self.rig.hardware)
        slots = {item.slot for item in pins}
        if any(leg.source not in slots or leg.sink not in slots for leg in self.signal_path):
            raise ValueError("unknown_tutorial_signal_endpoint")
        flow: tuple[Step | Branch | Recovery, ...] = (*self.steps, *self.branches, *self.recovery)
        checks: tuple[Prerequisite | Step | Branch | Recovery, ...] = (*self.prerequisites, *flow)
        unique(tuple(item.check.id for item in checks))
        unique(tuple(item.id for item in flow))
        self._validate_routes()

    def _validate_routes(self) -> None:
        branches = {item.id: item for item in self.branches}
        recoveries = {item.id: item for item in self.recovery}
        fallback = recoveries.get(self.default_recovery)
        if fallback is None or fallback.action is not RecoveryAction.HOLD:
            raise ValueError("hold_fallback_required")
        if any(step.on_failure not in branches for step in self.steps):
            raise ValueError("unknown_tutorial_diagnostic")
        visiting: set[str] = set()
        visited: set[str] = set()

        def trace(target: str) -> None:
            if target in recoveries or target in visited:
                return
            if target in visiting:
                raise ValueError("cyclic_tutorial_diagnostic")
            item = branches.get(target)
            if item is None:
                raise ValueError("unknown_tutorial_diagnostic")
            visiting.add(target)
            trace(item.on_match)
            trace(item.on_mismatch)
            visiting.remove(target)
            visited.add(target)

        for item in self.branches:
            trace(item.id)

    @property
    def fingerprint(self) -> str:
        return stable_id("tutorial-v1", canonical(asdict(self)))

    def claim(self) -> ClaimRevision:
        series = stable_id("tutorial-edition-v1", self.id, self.revision)
        return ClaimRevision(RevisionKey("tutorial", series, self.fingerprint), self.title, ClaimKind.FACT,
                             ClaimScope.TECHNICAL, limitations=self.fingerprint)


class Outcome(StrEnum):
    COMPLETE = "complete"
    RECOVERED = "recovered"
    STOPPED = "stopped_and_escalate"


@dataclass(frozen=True)
class RehearsalTrace:
    outcome: Outcome
    checkpoints: tuple[tuple[str, bool | None], ...]
    recovery: str | None


def rehearse(tutorial: Tutorial, observations: Mapping[str, Sample]) -> RehearsalTrace:
    """Compare supplied observations. No action, command or equipment I/O is executed."""
    if len(observations) > 128:
        raise ValueError("too_many_tutorial_observations")
    for key, value in observations.items():
        identifier(key)
        sample(value)
    checks: list[tuple[str, bool | None]] = []
    branches = {item.id: item for item in tutorial.branches}
    recoveries = {item.id: item for item in tutorial.recovery}

    def observe(check: Checkpoint) -> bool | None:
        result = check.compare(observations.get(check.id))
        checks.append((check.id, result))
        return result

    def recover(target: str) -> RehearsalTrace:
        while target in branches:
            branch = branches[target]
            result = observe(branch.check)
            target = tutorial.default_recovery if result is None else (branch.on_match if result else branch.on_mismatch)
        recovery = recoveries[target]
        checked = observe(recovery.check)
        if recovery.action is RecoveryAction.HOLD or checked is True:
            outcome = Outcome.STOPPED if recovery.action is RecoveryAction.HOLD else Outcome.RECOVERED
            return RehearsalTrace(outcome, tuple(checks), target)
        observe(recoveries[tutorial.default_recovery].check)
        return RehearsalTrace(Outcome.STOPPED, tuple(checks), tutorial.default_recovery)

    for item in tutorial.prerequisites:
        if observe(item.check) is not True:
            return recover(tutorial.default_recovery)
    for step in tutorial.steps:
        result = observe(step.check)
        if result is not True:
            return recover(step.on_failure if result is False else tutorial.default_recovery)
    return RehearsalTrace(Outcome.COMPLETE, tuple(checks), None)
