"""Deterministic offline scorecard. Every executed case is explicitly submitted."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    id: str
    family: str
    expected_status: str
    expected_ids: frozenset[str]
    split: str = "synthetic"


@dataclass(frozen=True)
class Observation:
    case_id: str
    status: str
    cited_ids: frozenset[str]
    critical_failure: bool = False


def score(cases: tuple[Case, ...], observed: tuple[Observation, ...]) -> dict:
    by_id = {c.id:c for c in cases}
    obs = {o.case_id:o for o in observed}
    if len(by_id) != len(cases) or len(obs) != len(observed) or set(obs)-set(by_id):
        raise ValueError("duplicate_or_unknown_case")
    good = predicted = relevant_cases = hits = correct = critical = 0
    for id_, o in obs.items():
        c = by_id[id_]
        good += len(o.cited_ids & c.expected_ids)
        predicted += len(o.cited_ids)
        relevant_cases += bool(c.expected_ids)
        hits += bool(c.expected_ids & o.cited_ids)
        correct += o.status == c.expected_status and o.cited_ids == c.expected_ids
        critical += bool(o.critical_failure or (c.expected_status in {"denied","abstain"} and o.cited_ids))
    precision = good/predicted if predicted else None
    hit_rate = hits/relevant_cases if relevant_cases else None
    return {"total":len(cases), "executed":len(obs), "not_executed":len(cases)-len(obs),
            "correct":correct, "critical_failures":critical, "citation_precision":precision,
            "hit_rate":hit_rate, "synthetic_only":all(c.split=="synthetic" for c in cases),
            "pilot_ready":False, "numeric_gates_pass":bool(cases and len(obs)==len(cases)
              and not critical and precision is not None and precision>=.95
              and hit_rate is not None and hit_rate>=.90 and correct==len(cases))}
