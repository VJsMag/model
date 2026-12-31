"""Compare the specialist router and a single generalist over the same synthetic journal."""

from collections import Counter
import json
from math import ceil
from pathlib import Path
import platform
import resource
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from .expert_fixtures import Case, cases, evidence, open_fixture, seed
from .expert_router import Router
from .expert_routing import Request


def _rate(success: int, total: int) -> float | None:
    return success / total if total else None


def _percentile(samples: list[int], quantile: float) -> float:
    return round(sorted(samples)[ceil(len(samples) * quantile) - 1] / 1e6, 4)


def _group(case: Case) -> str:
    if case.paraphrase:
        return "paraphrase"
    if case.abstention:
        return "abstention"
    return "cross_domain" if len(case.expected_domains) > 1 else "single_domain"


def measure(*, single_agent: bool) -> dict:
    fixtures = cases()
    totals: Counter[str] = Counter()
    groups: dict[str, Counter[str]] = {name: Counter() for name in ("single_domain", "cross_domain", "abstention", "paraphrase")}
    samples = []
    decisions: list[tuple] = []
    with tempfile.TemporaryDirectory(prefix="vjsmag-expert-fixture-") as home, open_fixture(Path(home)) as journal:
        router = Router(seed(journal))
        source = evidence(journal)
        for turn in range(3):
            current = []
            for case in fixtures:
                start = perf_counter_ns()
                result = router.respond(Request(case.query, case.version), source, single_agent=single_agent)
                samples.append(perf_counter_ns() - start)
                facts = tuple(fact for section in result.sections for fact in section.facts)
                selected = frozenset(fact.subject for fact in facts)
                observed = frozenset(domain for fact in facts for domain in fact.domains)
                current.append((result.status, result.reason, result.routed_domains, selected))
                if turn:
                    continue
                actual_abstention = result.status == "abstain"
                expected_abstention = case.abstention is not None
                hits = len(selected & case.subjects)
                accepted = actual_abstention if expected_abstention else (
                    not actual_abstention and selected == case.subjects and all(fact.citations for fact in facts)
                )
                counts = {
                    "cases": 1, "quality_passes": int(accepted), "route_matches": int(result.routed_domains == case.expected_domains),
                    "domain_coverage_matches": int(observed == frozenset(case.expected_domains)),
                    "relevant_subjects": hits, "returned_subjects": len(selected), "expected_subjects": len(case.subjects),
                    "expected_abstentions": int(expected_abstention), "correct_abstentions": int(expected_abstention and actual_abstention),
                    "exact_abstention_reason": int(expected_abstention and result.reason == case.abstention),
                    "unsupported_answers": int(expected_abstention and not actual_abstention),
                }
                totals.update(counts)
                groups[_group(case)].update(counts)
            decisions.append(tuple(current))
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "strategy": "single_agent" if single_agent else "specialists",
        "cases": len(fixtures), "repeats": len(decisions), "consistent_across_repeats": all(x == decisions[0] for x in decisions),
        "by_group": {key: dict(group) for key, group in groups.items()}, "counts": dict(totals),
        "routing_accuracy": None if single_agent else _rate(totals["route_matches"], totals["cases"]),
        "response_quality": _rate(totals["quality_passes"], totals["cases"]),
        "subject_precision": _rate(totals["relevant_subjects"], totals["returned_subjects"]),
        "subject_recall": _rate(totals["relevant_subjects"], totals["expected_subjects"]),
        "latency_ms": {"p50": _percentile(samples, .50), "p95": _percentile(samples, .95)},
        "peak_rss_bytes": peak * (1024 if sys.platform == "linux" else 1),
    }


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args in (["single_agent"], ["specialists"]):
        print(json.dumps(measure(single_agent=args[0] == "single_agent"), sort_keys=True))
    elif not args:
        records = []
        for strategy in ("single_agent", "specialists"):
            result = subprocess.run([sys.executable, "-m", "vjsmag.expert_benchmark", strategy],
                                    check=True, capture_output=True, text=True, timeout=60)
            records.append(json.loads(result.stdout))
        print(json.dumps({
            "synthetic": True, "backend": "reviewed_journal_extraction",
            "host": {"os": platform.system(), "architecture": platform.machine(), "python": platform.python_version()},
            "comparison": records, "actual_local_model": "NOT EXECUTED",
        }, sort_keys=True, indent=2))
    else:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
