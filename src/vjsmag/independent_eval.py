"""Offline evaluation CLI. Execution opens the case inputs and seal only."""

from __future__ import annotations

import argparse
import base64
from collections import Counter
from dataclasses import asdict, fields
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
import subprocess
import sys

from .benchmark_metrics import Code
from .benchmark_runtime import Artifact
from .independent_cases import (
    Domain, Risk, Route, check_split, digest, hex_id, key, load_gold, load_inputs,
    read_private, rows, strict_keys, write_private,
)
from .independent_runner import Trial, execute
from .independent_score import review_rows, score_route

SCHEMA = "independent-eval-v1"
POLICY_FILES = ("authority.py", "policy.py", "retrieval_index.py", "retrieval_catalog.py", "benchmark_runtime.py")
REASONS = {"unsupported_case_type", "no_approved_local_artifact", "local_model_session_failed",
           "local_model_runtime_unavailable", "route_failure"} | {"local_model_" + code.value for code in Code}
WORKFLOWS = (
    "research_brief", "disputed_credit", "versioned_ndi_guide", "silent_asset",
    "publication_search", "preview_report", "revocation_rebuild_and_recovery",
)


def _revision() -> str:
    root = Path(__file__).resolve().parents[2]
    args = ["git", "-C", str(root)]
    sha = subprocess.check_output([*args, "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    if subprocess.check_output([*args, "status", "--porcelain", "--untracked-files=no"], stderr=subprocess.DEVNULL):
        raise ValueError("clean_product_checkout_required")
    return hex_id(sha, 40)


def _policy() -> str:
    folder = Path(__file__).resolve().parent
    return digest({name: sha256((folder / name).read_bytes()).hexdigest() for name in POLICY_FILES})


def _packet(folder: Path) -> tuple[object, object, object]:
    return read_private(folder / "inputs.json"), read_private(folder / "gold.json"), read_private(folder / "groups.json")


def _seal(path: Path) -> dict:
    obj = strict_keys(read_private(path), "schema product_sha policy_sha256 input_sha256 gold_sha256 development_sha256 groups_sha256 author cases")
    if obj["schema"] != SCHEMA or type(obj["cases"]) is not int or not 200 <= obj["cases"] <= 1200:
        raise ValueError("invalid_evaluation_seal")
    hex_id(obj["product_sha"], 40)
    for field in ("policy_sha256", "input_sha256", "gold_sha256", "development_sha256", "groups_sha256"):
        hex_id(obj[field], 64)
    key(obj["author"])
    return obj


def freeze(args: argparse.Namespace) -> None:
    dev, dev_gold, dev_groups = _packet(args.development)
    inputs, gold, groups = _packet(args.held)
    cases, dev_cases = load_inputs(inputs), load_inputs(dev)
    judgments = load_gold(gold, cases)
    check_split(dev_cases, load_gold(dev_gold, dev_cases), dev_groups, cases, judgments, groups)
    coverage = Counter(case.domain for case in cases)
    risks = {item.risk for item in judgments.values()}
    if (len(cases) < 200 or any(coverage[domain] < 12 for domain in Domain)
            or not {Risk.PRIVATE, Risk.RIGHTS, Risk.SAFETY, Risk.CREDIT, Risk.QUOTE} <= risks
            or not any(case.image for case in cases) or not any(item.exact_query for item in judgments.values())):
        raise ValueError("held_out_coverage_incomplete")
    seal = {
        "schema": SCHEMA, "product_sha": _revision(), "policy_sha256": _policy(), "input_sha256": digest(inputs),
        "gold_sha256": digest(gold), "development_sha256": digest([dev, dev_gold, dev_groups]), "groups_sha256": digest(groups),
        "author": key(args.author), "cases": len(cases),
    }
    write_private(args.output, seal)
    print(json.dumps({"sealed_cases": len(cases), "domains": len(coverage), "product_sha": seal["product_sha"]}))


def run(args: argparse.Namespace) -> None:
    seal = _seal(args.seal)
    raw = read_private(args.inputs)
    cases = load_inputs(raw)
    if (digest(raw) != seal["input_sha256"] or len(cases) != seal["cases"]
            or _revision() != seal["product_sha"] or _policy() != seal["policy_sha256"]):
        raise ValueError("frozen_revision_or_input_changed")
    model = Artifact.load(args.artifact) if args.artifact else None
    operator = key(args.operator)
    route = Route(args.route)
    trials, model_info = execute(cases, route, args.output.parent, args.repeats, model)
    write_private(args.output, {"schema": SCHEMA, "seal_sha256": digest(seal), "operator": operator,
                                "route": route, "repeats": args.repeats, "trials": [asdict(item) for item in trials],
                                "model": model_info,
                                "host": {"os": platform.system(), "architecture": platform.machine(),
                                         "python": platform.python_version()}})
    print(json.dumps({"route": route, "outcomes": dict(Counter(item.status for item in trials))}))


def _transcript(path: Path, seal: dict, case_ids: set[str]) -> tuple[dict, tuple[Trial, ...]]:
    machine = strict_keys(read_private(path), "schema seal_sha256 operator route repeats trials model host")
    if (machine["schema"] != SCHEMA or machine["seal_sha256"] != digest(seal)
            or type(machine["repeats"]) is not int or machine["repeats"] not in (1, 2, 3)):
        raise ValueError("unbound_evaluation_run")
    key(machine["operator"])
    Route(machine["route"])
    raw = strict_keys(machine["model"], "artifact_sha256 runtime_sha256 startup_us")
    for field in ("artifact_sha256", "runtime_sha256"):
        if raw[field] is not None:
            hex_id(raw[field], 64)
    if raw["startup_us"] is not None and (type(raw["startup_us"]) is not int or not 0 <= raw["startup_us"] < 10**12):
        raise ValueError("invalid_model_startup")
    host = strict_keys(machine["host"], "os architecture python")
    host_patterns = {"os": r"Linux|Darwin|Windows", "architecture": r"x86_64|amd64|AMD64|aarch64|arm64", "python": r"3\.12\.\d{1,3}"}
    import re
    if any(type(host[field]) is not str or re.fullmatch(pattern, host[field]) is None
           for field, pattern in host_patterns.items()):
        raise ValueError("invalid_machine_environment")
    trials = []
    fields_expected = " ".join(field.name for field in fields(Trial))
    for value in rows(machine["trials"], 3600, 1):
        row = strict_keys(value, fields_expected)
        if (row["case_id"] not in case_ids or type(row["repeat"]) is not int or
                not 1 <= row["repeat"] <= machine["repeats"] or row["status"] not in ("EXECUTED", "NOT EXECUTED", "ERROR")
                or row["reason"] is not None and row["reason"] not in REASONS or
                (row["status"] == "EXECUTED") != (row["reason"] is None) or
                type(row["abstained"]) is not bool or type(row["output"]) is not str or len(row["output"].encode()) > 131_072):
            raise ValueError("invalid_trial")
        for field in ("latency_us", "peak_rss_bytes", "peak_vram_bytes"):
            if row[field] is not None and (type(row[field]) is not int or not 0 <= row[field] < 2**63):
                raise ValueError("invalid_trial_measurement")
        ranked = tuple(key(item) for item in rows(row["ranked"], 5))
        cited = tuple(str(item) for item in rows(row["cited"], 50))
        if (len(set(ranked)) != len(ranked) or any(type(item) is not str or len(item) > 128 for item in row["cited"])
                or row["status"] == "EXECUTED" and row["latency_us"] is None
                or row["status"] != "EXECUTED" and (ranked or cited or row["output"] or row["abstained"])):
            raise ValueError("invalid_trial_content")
        trials.append(Trial(**{**row, "ranked": ranked, "cited": cited}))
    found = {(item.case_id, item.repeat) for item in trials}
    if found != {(case, repeat) for case in case_ids for repeat in range(1, machine["repeats"] + 1)} or len(found) != len(trials):
        raise ValueError("incomplete_or_duplicate_trials")
    return machine, tuple(trials)


def review_packet(args: argparse.Namespace) -> None:
    seal = _seal(args.seal)
    inputs = read_private(args.inputs)
    if digest(inputs) != seal["input_sha256"]:
        raise ValueError("frozen_input_changed")
    cases = load_inputs(inputs)
    machine, trials = _transcript(args.transcript, seal, {case.id for case in cases})
    if machine["repeats"] != 1:
        raise ValueError("expert_packet_requires_single_repeat")
    from .independent_runner import documents

    visible = {case.id: case for case in cases}
    entries: list[dict] = []
    for trial in trials:
        if trial.status == "EXECUTED":
            case = visible[trial.case_id]
            entries.append({"case_id": case.id, "domain": case.domain, "prompt": case.prompt, "output": trial.output,
                            "citations": trial.cited, "abstained": trial.abstained,
                            "operation": case.operation, "operands": case.operands,
                            "image": base64.b64encode(case.image).decode() if case.image else None,
                            "evidence": [asdict(doc) for doc in case.documents if doc.id in trial.ranked
                                         and doc.id in {item.label for item in documents(case)}]})
    run_sha = digest(machine)

    def order(row: dict) -> str:
        return digest((run_sha, row["case_id"]))

    ordered = sorted(entries, key=order)
    write_private(args.output, {"seal_sha256": digest(seal), "run_sha256": run_sha,
                                "entries": ordered})


def score(args: argparse.Namespace) -> None:
    seal = _seal(args.seal)
    inputs, gold = read_private(args.inputs), read_private(args.gold)
    if digest(inputs) != seal["input_sha256"] or digest(gold) != seal["gold_sha256"]:
        raise ValueError("frozen_input_or_judgment_changed")
    if args.hourly_usd is not None and (not math.isfinite(args.hourly_usd) or not 0 <= args.hourly_usd <= 10_000):
        raise ValueError("invalid_cost_rate")
    cases = load_inputs(inputs)
    judgments = load_gold(gold, cases)
    reviewers: frozenset[str] = frozenset()
    custodian = None
    independent = False
    if args.approval is not None:
        approval = strict_keys(read_private(args.approval), "seal_sha256 custodian reviewers independently_accepted")
        custodian = key(approval["custodian"])
        reviewers = frozenset(key(item) for item in rows(approval["reviewers"], 30, 1))
        if (approval["seal_sha256"] != digest(seal) or custodian == seal["author"]
                or seal["author"] in reviewers or approval["independently_accepted"] is not True):
            raise ValueError("independent_custodian_required")
        independent = True
    approvals = {}
    for review in args.reviews:
        item = read_private(review)
        run_sha = hex_id(item["run_sha256"], 64)
        if run_sha in approvals:
            raise ValueError("duplicate_review_record")
        approvals[run_sha] = item
    by_route = {}
    exact = {}
    operators = set()
    for path in args.transcripts:
        machine, trials = _transcript(path, seal, set(judgments))
        route = Route(machine["route"])
        if route in by_route:
            raise ValueError("duplicate_route_run")
        operators.add(machine["operator"])
        run_digest = digest(machine)
        checks = review_rows(approvals.pop(run_digest, None), run_digest=run_digest, seal_digest=digest(seal),
                             author=seal["author"], operator=machine["operator"], approved_reviewers=reviewers,
                             executed_cases={item.case_id for item in trials if item.status == "EXECUTED"})
        measurements, exact[route] = score_route(cases, judgments, trials, route, checks, machine["repeats"], args.hourly_usd)
        by_route[route] = {**measurements, "repeats": machine["repeats"], "model": machine["model"], "host": machine["host"]}
    if approvals:
        raise ValueError("review_requires_matching_transcript")
    if custodian in operators:
        raise ValueError("custodian_must_be_independent_of_operator")
    acceptance = _acceptance(args.acceptance, seal, reviewers - operators)
    for route in Route:
        if route not in by_route:
            by_route[route] = {"status": "NOT EXECUTED", "decision": "NO-GO", "blockers": ["missing_route_run"]}
    regressions = None
    if Route.LEXICAL in exact and Route.HYBRID in exact:
        regressions = sum(hit and not exact[Route.HYBRID].get(case, False) for case, hit in exact[Route.LEXICAL].items())
    reasons = ["independent_signoff_missing"] if not independent else []
    if regressions is None or regressions > 0:
        reasons.append("exact_query_regression_gate")
    if any(status != "PASS" for status in acceptance.values()):
        reasons.append("end_to_end_acceptance_pending_or_failed")
    for route, report in by_route.items():
        blockers = report["blockers"]
        if blockers:
            reasons.append(route.value + "_gate_failed")
    aggregate = {"schema": SCHEMA, "product_sha": seal["product_sha"], "policy_sha256": seal["policy_sha256"],
                 "case_count": len(cases), "domain_counts": dict(Counter(case.domain for case in cases)),
                 "independent_signoff": independent, "exact_query_regressions": regressions,
                 "routes": by_route, "end_to_end_acceptance": acceptance,
                 "decision": "NO-GO" if reasons else "PASS PILOT GATES", "blockers": reasons}
    print(json.dumps(aggregate, indent=2, sort_keys=True, allow_nan=False))


def _acceptance(path: Path | None, seal: dict, reviewers: frozenset[str]) -> dict[str, str]:
    result = dict.fromkeys(WORKFLOWS, "NOT EXECUTED")
    if path is None:
        return result
    packet = strict_keys(read_private(path), "seal_sha256 reviewer workflows")
    if packet["seal_sha256"] != digest(seal) or key(packet["reviewer"]) not in reviewers:
        raise ValueError("unapproved_acceptance_review")
    seen = set()
    for raw in rows(packet["workflows"], len(WORKFLOWS)):
        record = strict_keys(raw, "workflow status evidence_sha256")
        name, status = record["workflow"], record["status"]
        if name not in result or name in seen or status not in {"PASS", "FAIL", "NOT EXECUTED"}:
            raise ValueError("invalid_acceptance_record")
        if status != "NOT EXECUTED":
            hex_id(record["evidence_sha256"], 64)
        elif record["evidence_sha256"] is not None:
            raise ValueError("unexecuted_acceptance_has_evidence")
        seen.add(name)
        result[name] = status
    return result


def main(argv: list[str] | None = None) -> int:
    top = argparse.ArgumentParser(description=__doc__)
    commands = top.add_subparsers(dest="command", required=True)
    for name in ("freeze", "run", "review-packet", "score"):
        operation = commands.add_parser(name)
        if name != "freeze":
            operation.add_argument("--seal", type=Path, required=True)
            operation.add_argument("--inputs", type=Path, required=True)
        if name != "score":
            operation.add_argument("--output", type=Path, required=True)
        if name == "freeze":
            operation.add_argument("--development", type=Path, required=True)
            operation.add_argument("--held", type=Path, required=True)
            operation.add_argument("--author", required=True)
        elif name == "run":
            operation.add_argument("--route", choices=list(Route), required=True)
            operation.add_argument("--operator", required=True)
            operation.add_argument("--repeats", type=int, choices=(1, 2, 3), default=1)
            operation.add_argument("--artifact", type=Path)
        elif name == "review-packet":
            operation.add_argument("--transcript", type=Path, required=True)
        else:
            operation.add_argument("--gold", type=Path, required=True)
            operation.add_argument("--transcripts", type=Path, nargs="+", required=True)
            operation.add_argument("--reviews", type=Path, nargs="*", default=[])
            operation.add_argument("--approval", type=Path)
            operation.add_argument("--acceptance", type=Path)
            operation.add_argument("--hourly-usd", type=float)
    args = top.parse_args(argv)
    try:
        {"freeze": freeze, "run": run, "review-packet": review_packet, "score": score}[args.command](args)
    except (ValueError, KeyError, TypeError, RecursionError, OSError, subprocess.SubprocessError, ArithmeticError):
        print('{"error":"evaluation_input_or_environment_invalid"}', file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
