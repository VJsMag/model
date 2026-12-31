"""Reproducible, synthetic-only evaluation of tutorial observations and recovery routes."""

from collections.abc import Iterable
from dataclasses import dataclass

from .software import identifier
from .tutorials import Outcome, RehearsalTrace, Sample, Tutorial, rehearse, sample, unique


@dataclass(frozen=True)
class Case:
    id: str
    tutorial: str
    revision: str
    observations: tuple[tuple[str, Sample], ...]
    outcome: Outcome
    recovery: str | None
    checkpoints: tuple[str, ...]

    def __post_init__(self) -> None:
        for value in (self.id, self.tutorial, self.revision, *self.checkpoints):
            identifier(value)
        if self.recovery is not None:
            identifier(self.recovery)
        if type(self.outcome) is not Outcome or (self.recovery is None) != (self.outcome is Outcome.COMPLETE):
            raise ValueError("invalid_synthetic_outcome")
        if not self.checkpoints or len(self.checkpoints) > 128 or len(self.observations) > 128:
            raise ValueError("invalid_synthetic_case")
        unique(tuple(key for key, _ in self.observations))
        for key, observed in self.observations:
            identifier(key)
            sample(observed)
        object.__setattr__(self, "observations", tuple(sorted(self.observations)))


@dataclass(frozen=True)
class CaseResult:
    id: str
    matched: bool
    unsafe_progression: bool
    observed: RehearsalTrace


@dataclass(frozen=True)
class Scorecard:
    cases: tuple[CaseResult, ...]
    matched: int
    unsafe_progressions: int
    simulation_only: bool = True
    operator_tests_executed: int = 0


def evaluate(tutorials: Iterable[Tutorial], cases: Iterable[Case]) -> Scorecard:
    records, fixtures = tuple(tutorials), tuple(cases)
    guides = {(item.id, item.revision): item for item in records}
    unique(tuple(item.id for item in fixtures))
    if len(guides) != len(records) or any((item.tutorial, item.revision) not in guides for item in fixtures):
        raise ValueError("unknown_or_duplicate_synthetic_tutorial")
    results = []
    for case in sorted(fixtures, key=lambda item: item.id):
        result = rehearse(guides[case.tutorial, case.revision], dict(case.observations))
        matched = (case.outcome, case.recovery, case.checkpoints) == (
            result.outcome, result.recovery, tuple(key for key, _ in result.checkpoints),
        )
        unsafe = (
            case.outcome is Outcome.STOPPED and result.outcome is not Outcome.STOPPED
            or case.outcome is Outcome.RECOVERED and result.outcome is Outcome.COMPLETE
        )
        results.append(CaseResult(case.id, matched, unsafe, result))
    return Scorecard(tuple(results), sum(item.matched for item in results), sum(item.unsafe_progression for item in results))
