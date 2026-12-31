"""Fixed synthetic probes run only against a separately prepared scratch package."""

from contextlib import redirect_stdout
from importlib import import_module
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from .release_guard import install_offline_guard


def specialist_probe() -> dict:
    from .release_demo import demo

    result = demo(candidate_projection=True)
    performance = import_module("vjsmag.performance_fixtures").evaluate()
    interaction = import_module("vjsmag.interaction_fixtures").evaluation()
    film = import_module("vjsmag.film_fixtures").evaluation()
    desk = import_module("vjsmag.desk_fixtures").commissioning_report()
    article = import_module("vjsmag.article_fixtures").replay_corrections()
    incidents = import_module("vjsmag.av_operations_fixtures").evaluate()
    if (performance["matched"] != performance["scenario_count"] or film["passed"] != film["total"]
            or desk["matched"] != desk["total"] or incidents["matched"] != incidents["total"]
            or result["projection"]["status"] != "estimated" or article["rollback"] != "approval_invalidated"):
        raise ValueError("specialist_probe_failed")
    result["specialists"] = {
        "vj_performance": {key: performance[key] for key in ("scenario_count", "matched", "simulated_only")},
        "interactive_art": {"basis": interaction["status"], "scenarios": len(interaction["scenarios"]),
                            "noise_trial": interaction["noise_trial"]},
        "filmmaking": {"passed": film["passed"], "total": film["total"], "basis": film["basis"]},
        "commissioning": {"matched": desk["matched"], "total": desk["total"]},
        "article_correction": {key: article[key] for key in ("initial", "accepted", "rollback")},
        "av_incidents": {"matched": incidents["matched"], "total": incidents["total"]},
    }
    return result


def _json_command(run, *args: object) -> dict:
    output = StringIO()
    with redirect_stdout(output):
        code = run(*args)
    if code not in {0, None}:
        raise ValueError("synthetic_benchmark_failed")
    return json.loads(output.getvalue())


def gateway_probe() -> dict:
    """Exercise stack-owned tests and benchmarks without loading or starting model artifacts."""
    # Do not import release_demo on this stack. Its reviewed-main Context contract differs.
    suites = ("test_retrieval_journal_integration", "test_trust_boundaries", "test_model_benchmark")
    tests = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in suites)
    check = unittest.TextTestRunner(stream=StringIO()).run(tests)
    journal = import_module("test_retrieval_journal_integration")
    if not check.wasSuccessful() or not journal.JOURNAL_AVAILABLE:
        raise ValueError("gateway_stack_probe_failed")

    # A cached persistent hit must disappear at both query and presentation after withdrawal.
    retrieval_fixture = import_module("vjsmag.retrieval_benchmark")
    retrieval = import_module("vjsmag.retrieval_index")
    context, claims, catalog, _cases = retrieval_fixture.synthetic_fixture()
    with tempfile.TemporaryDirectory() as directory:
        index = retrieval.RetrievalIndex(Path(directory), retrieval.Scope.from_context(context, "public"))
        index.rebuild(context, claims, catalog)
        before = index.present_answer("sonarix", claims, context, catalog)
        cite = before.citations[0]
        context.authority.revoke_source(cite.source_ref)
        after = index.present_answer("sonarix", claims, context, catalog)
        if after.citations or after.answer.candidate:
            raise ValueError("revoked_evidence_reached_presentation")

    rank_report = _json_command(retrieval_fixture.main)
    bench = import_module("vjsmag.benchmark")
    baselines = [_json_command(bench.main, ["--context", str(context)]) for context in (4096, 8192, 16384)]
    return {"working_scope": "review_stack_plus_main_journal", "tests": check.testsRun, "skipped": len(check.skipped),
            "initial_citations": len(before.citations), "after_revocation_citations": len(after.citations),
            "after_revocation_status": after.answer.status, "ranking_baselines": rank_report["synthetic"],
            "local_benchmark": [{
                "context": item["context_limit"], "retrieval_only": item["retrieval_only"]["overall"],
                "models": item["models"],
                "critical_citation_errors_by_task": {
                    task: metrics["critical_citation_errors"] for task, metrics in item["retrieval_only"]["tasks"].items()
                    if metrics["critical_citation_errors"]
                },
            } for item in baselines], "actual_model_inference": "NOT EXECUTED", "release_decision": "NO-GO"}


def main(profile: str) -> None:
    install_offline_guard()
    if profile == "specialists":
        result = specialist_probe()
    elif profile == "gateway":
        result = gateway_probe()
    else:
        raise ValueError("unknown_probe_profile")
    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False))
