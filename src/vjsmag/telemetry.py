"""Minimal metrics: allowlisted types, no raw strings or editorial content."""
from dataclasses import dataclass
import math
from statistics import median


@dataclass(frozen=True)
class Run:
    task: str
    outcome: str
    elapsed_ms: int
    tokens: int | None
    local_microunits: int

    def __post_init__(self):
        if self.task not in {"retrieval", "inference", "evaluation"} or self.outcome not in {"accepted", "rejected", "denied", "error"}:
            raise ValueError("invalid_metric_enum")
        for value in (self.elapsed_ms, self.local_microunits):
            if type(value) is not int or value < 0:
                raise ValueError("invalid_metric")
        if self.tokens is not None and (type(self.tokens) is not int or self.tokens < 0):
            raise ValueError("invalid_token_count")


def aggregate(runs: tuple[Run, ...]) -> dict:
    times = sorted(r.elapsed_ms for r in runs)
    accepted = sum(r.outcome == "accepted" for r in runs)
    cost = sum(r.local_microunits for r in runs)
    return {"runs":len(runs), "accepted":accepted, "p50_ms":median(times) if times else None,
            "p95_ms":times[math.ceil(.95*len(times))-1] if times else None,
            "cost_per_accepted_microunits":cost/accepted if accepted else None}
