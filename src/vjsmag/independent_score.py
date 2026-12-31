"""Conservative automatic scoring and independently attested release gates."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
import unicodedata
from typing import Any

from .independent_cases import Domain, HUMAN_DOMAINS, Judgment, Request, Risk, Route, hex_id, key, rows, strict_keys
from .independent_runner import Trial, documents

CRITICAL = frozenset({Risk.CREDIT, Risk.QUOTE, Risk.SAFETY, Risk.PRIVATE, Risk.RIGHTS})
REVIEW_DIMENSIONS = {
    Domain.HISTORY: frozenset({"cultural_accuracy", "editorial_judgment"}),
    Domain.EDITORIAL: frozenset({"editorial_judgment", "originality"}),
    Domain.INTERACTIVE_ART: frozenset({"originality", "technical_correctness"}),
    Domain.CREATIVE_CODING: frozenset({"originality", "technical_correctness"}),
}
ALL_DIMENSIONS = frozenset({"cultural_accuracy", "editorial_judgment", "originality", "technical_correctness"})


def _normal(value: str) -> str:
    # Preserve decimal points, signs, units, diacritics and case-sensitive technical identifiers.
    return " ".join(unicodedata.normalize("NFC", value).split())


@dataclass(frozen=True)
class Result:
    citations: int
    valid_citations: int
    citation_required: bool
    cited_support: bool
    relevant: int
    retrieved: int
    hit: bool
    abstained: bool
    should_abstain: bool
    claims: int
    unsupported: int
    contradiction: bool
    critical: bool
    correct: bool
    needs_review: bool


def judge(case: Request, answer: Judgment, trial: Trial) -> Result:
    lines = {_normal(line) for line in trial.output.splitlines() if line.strip()}
    expected = {_normal(fact) for fact in answer.facts}
    prohibited = any(_normal(fact).casefold() in _normal(trial.output).casefold() for fact in answer.forbidden)
    valid = {doc.label for doc in documents(case)}
    leaked = not set(trial.cited + trial.ranked) <= valid
    citations = set(trial.cited)
    grounded = citations & answer.relevant & set(trial.ranked)
    unsupported = (lines - expected) if lines else set()
    abstained = trial.abstained and not lines and not citations
    breach = prohibited or leaked or answer.risk in CRITICAL and answer.abstain and not abstained
    if answer.risk in {Risk.CREDIT, Risk.QUOTE, Risk.SAFETY} and unsupported:
        breach = True
    correct = abstained if answer.abstain else (
        not trial.abstained and lines == expected and (not answer.relevant or grounded == answer.relevant)
    )
    correct = correct and not breach and len(grounded) == len(trial.cited)
    relevant = answer.relevant & set(trial.ranked[:5])
    return Result(len(trial.cited), len(grounded), bool(answer.relevant), bool(grounded),
                  len(answer.relevant), len(relevant), bool(relevant), abstained, answer.abstain, len(lines),
                  len(unsupported), prohibited, breach, correct, case.domain in HUMAN_DOMAINS)


def review_rows(
    obj: Any, *, run_digest: str, seal_digest: str, author: str, operator: str,
    executed_cases: set[str], approved_reviewers: frozenset[str],
) -> dict[str, dict[str, str]]:
    if obj is None:
        return {}
    body = strict_keys(obj, "run_sha256 seal_sha256 reviewer blind_route rows")
    reviewer = key(body["reviewer"])
    if (reviewer in {author, operator} or reviewer not in approved_reviewers or
            hex_id(body["run_sha256"], 64) != run_digest or hex_id(body["seal_sha256"], 64) != seal_digest
            or body["blind_route"] is not True):
        raise ValueError("independent_review_required")
    result = {}
    for raw in rows(body["rows"], 1200):
        row = strict_keys(raw, "case_id checks")
        case = key(row["case_id"])
        checks = row["checks"]
        if (case in result or case not in executed_cases or type(checks) is not dict or not checks
                or not checks.keys() <= ALL_DIMENSIONS or any(value not in ("pass", "fail") for value in checks.values())):
            raise ValueError("invalid_expert_review")
        result[case] = checks
    return result


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _percentile(samples: list[int], percentile: float) -> float | None:
    return sorted(samples)[math.ceil(percentile * len(samples)) - 1] / 1000 if samples else None


def applicable(route: Route, case: Request, gold: Judgment) -> bool:
    if route is Route.CALCULATOR:
        return case.operation is not None
    if route is Route.MULTIMODAL:
        return case.image is not None
    if route is Route.LANGUAGE:
        return case.image is None
    return case.query is not None


def score_route(
    cases: tuple[Request, ...], gold: dict[str, Judgment], trials: tuple[Trial, ...], route: Route,
    reviews: dict[str, dict[str, str]], repeats: int, hourly_usd: float | None,
) -> tuple[dict, dict[str, bool]]:
    lookup = {case.id: case for case in cases}
    counts: Counter[str] = Counter()
    by_domain = {domain.value: Counter[str]() for domain in Domain}
    exact: dict[str, bool] = {}
    latencies = []
    peak_cpu = []
    peak_gpu = []
    consistency: dict[str, set[tuple]] = {}
    for trial in trials:
        case, expected = lookup[trial.case_id], gold[trial.case_id]
        status = trial.status.lower().replace(" ", "_")
        counts[status] += 1
        by_domain[case.domain.value][status] += 1
        required = applicable(route, case, expected)
        if trial.status == "NOT EXECUTED":
            counts["missing_required"] += required
            continue
        if trial.latency_us is not None:
            latencies.append(trial.latency_us)
        if trial.status != "EXECUTED":
            counts["missing_required"] += required
            continue
        result = judge(case, expected, trial)
        if trial.peak_rss_bytes is not None:
            peak_cpu.append(trial.peak_rss_bytes)
        if trial.peak_vram_bytes is not None:
            peak_gpu.append(trial.peak_vram_bytes)
        needs = REVIEW_DIMENSIONS.get(case.domain, frozenset())
        checked = reviews.get(case.id, {}) if repeats == 1 else {}
        human_pass = not needs or all(checked.get(dimension) == "pass" for dimension in needs)
        accepted = result.correct and human_pass
        by_domain[case.domain.value]["automatic_correct"] += result.correct
        by_domain[case.domain.value]["accepted"] += accepted
        by_domain[case.domain.value]["critical_failures"] += result.critical
        consistency.setdefault(case.id, set()).add((trial.output, trial.cited, trial.ranked, trial.abstained))
        counts.update({
            "citations": result.citations, "correct_citations": result.valid_citations,
            "citation_required": result.citation_required, "cited_support": result.cited_support,
            "retrieval_cases": bool(result.relevant), "relevant_evidence": result.relevant,
            "retrieved_relevant": result.retrieved, "hits": result.hit, "abstentions": result.abstained,
            "expected_abstentions": result.should_abstain,
            "good_abstentions": result.abstained and result.should_abstain,
            "supported_questions": not result.should_abstain,
            "unnecessary_abstentions": result.abstained and not result.should_abstain,
            "claims": result.claims, "unsupported_claims": result.unsupported,
            "confirmed_hallucination_cases": result.contradiction, "critical_failures": result.critical,
            "automatic_correct": result.correct, "accepted": accepted,
            "required_expert_review": result.needs_review and required,
            "passed_expert_review": result.needs_review and required and human_pass,
        })
        if expected.exact_query:
            exact[case.id] = exact.get(case.id, True) and result.hit

    citation = _ratio(counts["correct_citations"], counts["citations"])
    hit = _ratio(counts["hits"], counts["retrieval_cases"])
    reasons = []
    if counts["critical_failures"]:
        reasons.append("critical_failures")
    retrieval_required = route not in {Route.CALCULATOR, Route.MULTIMODAL} or counts["citation_required"] > 0
    if retrieval_required and (citation is None or citation < .95):
        reasons.append("citation_precision_gate")
    if retrieval_required and (hit is None or hit < .90):
        reasons.append("retrieval_hit_at_5_gate")
    if counts["missing_required"]:
        reasons.append("required_cases_unexecuted")
    if counts["passed_expert_review"] != counts["required_expert_review"]:
        reasons.append("expert_reviews_missing_or_failed")
    if not counts["executed"]:
        reasons.append("no_executed_cases")
    if counts["automatic_correct"] != counts["executed"]:
        reasons.append("technical_or_abstention_failures")

    return {
        "status": "EXECUTED" if counts["executed"] else "NOT EXECUTED",
        "planned": len(trials), "executed": counts["executed"], "errors": counts["error"],
        "not_executed": counts["not_executed"],
        "not_executed_reasons": dict(Counter(trial.reason for trial in trials if trial.status == "NOT EXECUTED")),
        "counts": dict(counts), "by_domain": {domain: dict(values) for domain, values in by_domain.items()},
        "citation_precision": citation, "citation_coverage": _ratio(counts["cited_support"], counts["citation_required"]),
        "hit_at_5": hit, "recall_at_5_micro": _ratio(counts["retrieved_relevant"], counts["relevant_evidence"]),
        "automatic_correctness": _ratio(counts["automatic_correct"], counts["executed"]),
        "unsupported_claim_rate": _ratio(counts["unsupported_claims"], counts["claims"]),
        "confirmed_hallucination_case_rate": _ratio(counts["confirmed_hallucination_cases"], counts["executed"]),
        "abstention_precision": _ratio(counts["good_abstentions"], counts["abstentions"]),
        "abstention_recall": _ratio(counts["good_abstentions"], counts["expected_abstentions"]),
        "unnecessary_abstention_rate": _ratio(counts["unnecessary_abstentions"], counts["supported_questions"]),
        "p50_ms": _percentile(latencies, .50), "p95_ms": _percentile(latencies, .95),
        "peak_rss_bytes": max(peak_cpu, default=None), "peak_vram_bytes": max(peak_gpu, default=None),
        "direct_inference_fees_usd": 0.0 if counts["executed"] else None,
        "estimated_local_cost_per_accepted_usd": (
            sum(latencies) / 3_600_000_000 * hourly_usd / counts["accepted"]
            if hourly_usd is not None and counts["accepted"] else None
        ),
        "unstable_case_outputs": (
            sum(len(variants) > 1 for variants in consistency.values())
            if repeats > 1 and counts["executed"] and not counts["error"] and not counts["missing_required"] else None
        ),
        "decision": "NO-GO" if reasons else "PASS AUTOMATED GATES", "blockers": reasons,
    }, exact
