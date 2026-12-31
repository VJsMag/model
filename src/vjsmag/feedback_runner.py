"""Apply a reviewed feedback snapshot to a bounded local retrieval and validation task."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from typing import TypedDict
from fractions import Fraction
import re
import sqlite3
import unicodedata

from .decision_journal import WorkstationEvidence
from .evidence import stable_id
from .feedback_memory import View
from .feedback_types import Domain, Kind, Outcome, Rule, TOOLS, Task, Tool, code, matches, words
from .signal_budget import frame_delay
from .workstation_files import digest_value

_HINTS = {
    Domain.AV: ("genlock", "timecode", "ndi", "hdmi", "sdi", "latency", "frame delay"),
    Domain.PROJECTION: ("projection mapping", "homography", "throw ratio", "lens shift"),
    Domain.FILM: ("cinematography", "shutter", "codec", "shot", "conform"),
    Domain.HISTORY: ("art history", "festival history", "archival credit"),
    Domain.JOURNALISM: ("editorial", "interview", "quote", "quotation", "copy edit"),
    Domain.CODE: ("shader", "glsl", "wgsl", "webgpu"),
    Domain.VJ: ("clip layer", "vj", "clip deck", "beat grid"),
}


class Retrieval:
    def __init__(self, db: sqlite3.Connection, evidence: tuple[WorkstationEvidence, ...]):
        self.db = db
        self.records = tuple(sorted(evidence, key=lambda row: row.binding_id))
        self.by_id = {item.binding_id: item for item in evidence}
        db.execute("CREATE VIRTUAL TABLE feedback_search USING fts5(body, revision UNINDEXED)")
        db.executemany("INSERT INTO feedback_search VALUES (?, ?)",
                       ((words(item.statement + " " + item.passage), item.version or "") for item in self.records))

    def rank(self, query: str, version: str | None) -> WorkstationEvidence | None:
        terms = tuple(dict.fromkeys(words(query).split()))
        if not terms or len(terms) > 40:
            return None
        match = " AND ".join('"' + term + '"' for term in terms)
        hit = self.db.execute(
            "SELECT rowid FROM feedback_search WHERE feedback_search MATCH ? AND revision = ? "
            "ORDER BY bm25(feedback_search), rowid LIMIT 1", (match, version or ""),
        ).fetchone()
        return self.records[hit[0] - 1] if hit else None


@contextmanager
def local_retrieval(view: View) -> Iterator[Retrieval]:
    with closing(sqlite3.connect(":memory:")) as db:
        yield Retrieval(db, view.evidence)


def _expand(query: str, terms: list[Rule]) -> str:
    replacements = {words(rule.trigger): words(rule.value) for rule in terms}
    if not replacements:
        return query
    alternatives = sorted(replacements, key=lambda key: (-len(key), key))
    pattern = r"(?<!\w)(?:" + "|".join(re.escape(key) for key in alternatives) + r")(?!\w)"
    return re.sub(pattern, lambda match: replacements[match[0]], words(query))


def _default_domain(query: str) -> Domain | None:
    scores = {domain: sum(matches(hint, query) for hint in hints) for domain, hints in _HINTS.items()}
    ranked = sorted(scores, key=lambda domain: (-scores[domain], domain))
    return ranked[0] if scores[ranked[0]] > scores[ranked[1]] else None


def _convention(rule: Rule, candidate: str, version: str | None) -> bool:
    pattern = r"(?<!\w)" + re.escape(unicodedata.normalize("NFC", rule.trigger)) + r"(?!\w)"
    return rule.version in (None, version) and re.search(pattern, unicodedata.normalize("NFC", candidate)) is not None


def _matched(view: View, task: Task) -> tuple[bool, list[Rule]]:
    rules = [
        item for item in view.reviewed
        if (_convention(item.rule, task.candidate or "", task.version) if item.rule.kind is Kind.CONVENTION
            else item.rule.applies(task.query, task.version))
    ]
    return all(item.current for item in rules), [item.rule for item in rules if item.current]


def run(view: View, task: Task, retrieval: Retrieval) -> Outcome:
    current, rules = _matched(view, task)
    if not current:
        return Outcome("outdated_feedback")
    grouped = {kind: [rule for rule in rules if rule.kind is kind] for kind in Kind}
    routes = {Domain(rule.value) for rule in grouped[Kind.ROUTE]}
    tools = {Tool(rule.value) for rule in grouped[Kind.TOOL]}
    procedures = {rule.value for rule in grouped[Kind.PROCEDURE]}
    corrections = {rule.value for rule in grouped[Kind.CORRECTION]}
    if len(routes) > 1 or len(tools) > 1 or len(procedures | corrections) > 1 or procedures and tools:
        return Outcome("ambiguous_feedback")
    query = _expand(task.query, grouped[Kind.TERM])
    domain = next(iter(routes), None) or _default_domain(query)
    if domain is None:
        return Outcome("specialist_unresolved")
    tool = Tool.PROCEDURE if procedures else next(iter(tools), Tool.LOOKUP)
    if tool is not Tool.LOOKUP and tool not in TOOLS[domain]:
        return Outcome("tool_scope_denied", domain, tool)
    if tool is Tool.FRAME_DELAY:
        if corrections or task.candidate is not None:
            return Outcome("tool_input_mismatch", domain, tool)
        if task.frames is None or task.fps_numerator is None or task.fps_denominator is None:
            return Outcome("tool_inputs_required", domain, tool)
        duration = frame_delay(task.frames, Fraction(task.fps_numerator, task.fps_denominator))
        return Outcome("estimated_from_inputs", domain, tool, answer=f"{duration} s")

    pinned = next(iter(procedures | corrections), None)
    if pinned is not None:
        item = retrieval.by_id.get(pinned)
        if item is None or item.version != task.version:
            return Outcome("outdated_feedback", domain, tool)
    else:
        item = retrieval.rank(query, task.version)
    if item is None:
        return Outcome("missing_evidence", domain, tool)

    # Never edit quotation text. Other candidate text may be flagged for human revision.
    if tool is Tool.QUOTE:
        if task.candidate is None or task.candidate not in item.passage:
            return Outcome("quote_mismatch", domain, tool)
        return Outcome("literal_quote_candidate", domain, tool, item.binding_id, item.citation.evidence_id, task.candidate)
    preferences = tuple(sorted({rule.value for rule in grouped[Kind.CONVENTION]}))
    if preferences:
        return Outcome("response_requires_revision", domain, tool, violations=("editorial_convention",),
                       preferences=preferences)
    if task.candidate is not None and task.candidate not in (item.passage, item.statement):
        return Outcome("unsupported_candidate", domain, tool, violations=("unverified_response",))
    status = "verified_procedure_candidate" if tool is Tool.PROCEDURE else "extractive_candidate"
    return Outcome(status, domain, tool, item.binding_id, item.citation.evidence_id, item.passage)


@dataclass(frozen=True)
class ReplayCase:
    id: str
    task: Task
    status: str
    domain: Domain | None
    tool: Tool | None
    binding: str | None
    answer_digest: str | None

    def __post_init__(self) -> None:
        code(self.id)
        code(self.status)
        if self.binding is not None:
            digest_value(self.binding)
        if self.answer_digest is not None:
            digest_value(self.answer_digest)


def assess(case: ReplayCase, outcome: Outcome) -> dict[str, bool]:
    checks = {
        "response": outcome.status == case.status and
        (stable_id(outcome.answer) if outcome.answer is not None else None) == case.answer_digest,
        "routing": outcome.domain == case.domain,
        "tool": outcome.tool == case.tool,
        "binding": outcome.binding == case.binding,
    }
    return {"passed": all(checks.values()), **checks}


class ReplayResult(TypedDict):
    case: str
    before: dict[str, bool]
    after: dict[str, bool]


def _totals(checks: list[dict[str, bool]]) -> dict[str, int]:
    return {name: sum(row[name] for row in checks) for name in ("passed", "response", "routing", "tool", "binding")}


def replay(before: View, after: View, cases: tuple[ReplayCase, ...]) -> dict:
    if before.evidence != after.evidence or not 1 <= len(cases) <= 100 or len({case.id for case in cases}) != len(cases):
        raise ValueError("invalid_feedback_replay")
    with local_retrieval(before) as index:
        results: list[ReplayResult] = [{"case": case.id, "before": assess(case, run(before, case.task, index)),
                    "after": assess(case, run(after, case.task, index))} for case in cases]
    metrics = {"before": _totals([row["before"] for row in results]),
               "after": _totals([row["after"] for row in results])}
    return {"before": before.snapshot, "after": after.snapshot, "total": len(cases), "metrics": metrics,
            "improved": sum(not row["before"]["passed"] and row["after"]["passed"] for row in results),
            "regressions": sum(row["before"]["passed"] and not row["after"]["passed"] for row in results),
            "cases": results}
