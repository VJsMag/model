"""Owner-only feedback operations for the workstation command."""

import argparse
from dataclasses import asdict
from pathlib import Path

from .decision_journal import DecisionJournal
from .feedback_memory import FeedbackMemory
from .feedback_runner import ReplayCase, local_retrieval, replay, run
from .feedback_types import Domain, Kind, Observation, ObservationKind, Origin, Rule, Task, Tool, Verdict
from .rights import Use
from .workstation_files import Config, atomic_write, json_private, keys
from .workstation_store import catalog


def register(parser: argparse.ArgumentParser) -> None:
    operations = parser.add_subparsers(dest="feedback_operation", required=True)
    for name in ("propose", "review", "snapshot", "activate", "rollback", "observe", "inspect", "status", "run", "replay"):
        command = operations.add_parser(name)
        if name != "status":
            command.add_argument("--request", type=Path, required=True)
        if name in ("inspect", "status", "run", "replay"):
            command.add_argument("--output", type=Path, required=True)


def _task(raw: object) -> Task:
    return Task(**keys(raw, "query version candidate frames fps_numerator fps_denominator"))


def _cases(raw: object) -> tuple[ReplayCase, ...]:
    if type(raw) is not list or not 1 <= len(raw) <= 100:
        raise ValueError("invalid_feedback_case_set")
    cases = []
    for value in raw:
        row = keys(value, "id task status domain tool binding answer_digest")
        cases.append(ReplayCase(row["id"], _task(row["task"]), row["status"],
                                Domain(row["domain"]) if row["domain"] is not None else None,
                                Tool(row["tool"]) if row["tool"] is not None else None,
                                row["binding"], row["answer_digest"]))
    return tuple(cases)


def feedback(root: Path, selected: Config, args: argparse.Namespace) -> tuple[dict, int]:
    operation = args.feedback_operation
    request = None if operation == "status" else json_private(args.request)
    with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
        memory = FeedbackMemory(journal, selected.scope(Use.VIEW), selected.operator)
        if operation == "propose":
            fields = "kind trigger value version origin"
            row = keys(request, fields + " issue" if type(request) is dict and "issue" in request else fields)
            proposal = memory.propose(Rule(Kind(row["kind"]), row["trigger"], row["value"], row["version"]),
                                      Origin(row["origin"]), issue=row.get("issue"))
            return {"status": "pending", "proposal": proposal}, 0
        if operation == "review":
            row = keys(request, "proposal verdict previous reason")
            review = memory.review(row["proposal"], Verdict(row["verdict"]), previous=row["previous"], reason=row["reason"])
            return {"status": "review_recorded", "review": review}, 0
        if operation == "snapshot":
            row = keys(request, "reviews parent")
            snapshot = memory.snapshot(catalog(row["reviews"]), parent=row["parent"])
            return {"status": "snapshot_staged", "snapshot": snapshot}, 0
        if operation in ("activate", "rollback"):
            row = keys(request, "snapshot previous reason")
            activation = memory.activate(row["snapshot"], previous=row["previous"], reason=row["reason"],
                                         rollback=operation == "rollback")
            return {"status": "snapshot_selected", "activation": activation, "snapshot": row["snapshot"]}, 0
        if operation == "observe":
            row = keys(request, "event case pattern kind")
            memory.observe(Observation(row["event"], row["case"], row["pattern"], ObservationKind(row["kind"])))
            return {"status": "observation_recorded"}, 0
        if operation == "inspect":
            row = keys(request, "proposal")
            with memory.inspect(row["proposal"]) as detail:
                atomic_write(args.output, detail)
            return {"status": "feedback_inspection"}, 0
        ids = catalog(json_private(root / "catalog.json"))
        if operation == "status":
            report = memory.status(ids)
            atomic_write(args.output, report)
            return {"status": "feedback_report", "issues": len(report["issues"]),
                    "outdated_rules": report["outdated_rules"]}, 0
        if operation == "run":
            task = _task(request)
            view = memory.current_view(ids)
            with local_retrieval(view) as index:
                outcome = run(view, task, index)
                cited = index.by_id.get(outcome.binding) if outcome.binding else None
            with memory.views(ids) as (current,):
                if current != view:
                    return {"status": "feedback_changed_during_run"}, 4
                atomic_write(args.output, {"snapshot": current.snapshot, "outcome": asdict(outcome),
                                           "citation": asdict(cited.citation) if cited else None})
            successful = outcome.answer is not None
            return {"status": outcome.status}, 0 if successful else 4
        row = keys(request, "before after cases")
        cases = _cases(row["cases"])
        with memory.views(ids, (row["before"], row["after"])) as (before, after):
            report = replay(before, after, cases)
            atomic_write(args.output, report)
        return {"status": "replayed", "total": report["total"], "regressions": report["regressions"]}, (
            4 if report["regressions"] else 0
        )
