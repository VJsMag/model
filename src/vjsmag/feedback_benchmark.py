"""Reproduce feedback, revocation and rollback on a public synthetic workload."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .decision_journal import DecisionJournal, EvidenceBinding, ReviewerRole
from .evidence import stable_id
from .feedback_memory import FeedbackMemory
from .feedback_runner import ReplayCase, local_retrieval, replay, run
from .feedback_types import Domain, Kind, Observation, ObservationKind, Origin, Rule, Task, Tool, Verdict
from .lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord, Finding,
    Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from .rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsScope, Use

NOW = datetime(2026, 9, 1, tzinfo=timezone.utc)
SCOPE = RightsScope(Use.VIEW, "CA", "local-workstation", "fixture-editorial")
REVIEWERS = {"fixture-editor": frozenset({ReviewerRole.EVIDENCE}),
             "fixture-operator": frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS})}


@dataclass(frozen=True)
class Sample:
    name: str
    text: str
    version: str | None = None
    authority: SourceKind = SourceKind.OFFICIAL_DOCUMENTATION
    claim_scope: ClaimScope = ClaimScope.TECHNICAL


def key(name: str) -> RevisionKey:
    return RevisionKey("feedback-fixture", name, "synthetic-r1")


SAMPLES = (
    Sample("old-mode", "Genlock profile amber for the fictitious baseline unit.", "2.4"),
    Sample("corrected-mode", "Genlock profile violet for the reviewed synthetic unit. Use the reference input only when the violet indicator is steady.", "2.4"),
    Sample("fixture-ui", "Genlock fixture setup uses the auxiliary path. Genlock fixture setup holds on standby."),
    Sample("procedure", "SDI checklist: read the format indicator, confirm the monitor is on input B, and leave the simulated output unchanged.",
           "9.0", SourceKind.REPRODUCED_TEST),
    Sample("programme", "Capsule attribution: the fictional programme credits Élia Nacre for the opening visuals.",
           claim_scope=ClaimScope.CREDIT, authority=SourceKind.EVENT),
    Sample("interview", "In the synthetic interview the artist said, “Only the rehearsal used a feedback loop.”",
           claim_scope=ClaimScope.HISTORY, authority=SourceKind.INTERVIEW),
    Sample("editorial", "The editorial scene report described a fictional rehearsal. The operator reported the outcome.",
           claim_scope=ClaimScope.HISTORY, authority=SourceKind.INTERVIEW),
    Sample("normal-ndi", "NDI bridge in the synthetic routing diagram uses the private test VLAN."),
)


def admit(journal: DecisionJournal, sample: Sample) -> str:
    operator = "fixture-operator"
    source = SourceRevision(key("source-" + sample.name), f"urn:synthetic:feedback:{sample.name}", sample.authority,
                            "Synthetic fixture publisher", sha256(sample.text.encode()).hexdigest(), "en",
                            product_version=sample.version)
    claim = ClaimRevision(key("claim-" + sample.name), sample.text, ClaimKind.FACT, sample.claim_scope,
                          product_version=sample.version)
    journal.add_source(source, reviewer=operator)
    journal.add_claim(claim, reviewer=operator)
    evidence = journal.add_evidence(EvidenceRecord(
        EvidenceKey(source.key, "synthetic-fixture", "fixture-editor", "feedback", 1, sample.name),
        Locator(LocatorKind.HEADING, "Published synthetic fixture", 0, len(sample.text)), sample.text,
    ), reviewer=operator)
    journal.add_review(Review("review-" + sample.name, claim.key, evidence, Finding.SUPPORTS, Confidence.HIGH,
                              "Human role exercised with a synthetic fixture."), reviewer=operator)
    component = MediaRevision(key("component-" + sample.name), source.key, MediaKind.PUBLICATION, (), ("fixture-holder",))
    journal.add_media(component, reviewer=operator)
    for use in (Use.INDEX, Use.VIEW, Use.QUOTE):
        journal.add_grant(RightsGrant(
            f"{sample.name}-{use}", component.key, "fixture-holder", replace(SCOPE, use=use),
            Consent.ALLOW, NOW - timedelta(days=1), NOW + timedelta(days=1),
            "Synthetic fixture grant.", "urn:fixture:feedback:rights",
        ), reviewer=operator)
    return journal.bind_evidence(EvidenceBinding(claim.key, evidence, component.key), reviewer=operator)


def corrections(ids: dict[str, str]) -> tuple[Rule, ...]:
    return (
        Rule(Kind.CORRECTION, "Genlock profile", ids["corrected-mode"], "2.4"),
        Rule(Kind.TERM, "blue sync tab", "genlock fixture"),
        Rule(Kind.ROUTE, "capsule attribution", Domain.HISTORY.value),
        Rule(Kind.TOOL, "frame delay", Tool.FRAME_DELAY.value),
        Rule(Kind.TOOL, "interview quote", Tool.QUOTE.value),
        Rule(Kind.TERM, "interview quote", "interview"),
        Rule(Kind.CONVENTION, "confirmed", "reported"),
        Rule(Kind.PROCEDURE, "SDI checklist", ids["procedure"], "9.0"),
    )


def cases(ids: dict[str, str]) -> tuple[ReplayCase, ...]:
    source = {sample.name: sample.text for sample in SAMPLES}

    def expected(case: str, task: Task, domain: Domain | None, tool: Tool | None, name: str | None = None,
                 *, status: str = "extractive_candidate", answer: str | None = None) -> ReplayCase:
        if answer is None and name and status != "literal_quote_candidate":
            answer = source[name]
        return ReplayCase(case, task, status, domain, tool, ids[name] if name else None,
                          stable_id(answer) if answer is not None else None)

    table = [
        expected("corrected_profile", Task("Genlock profile", "2.4"), Domain.AV, Tool.LOOKUP, "corrected-mode"),
        expected("normalized_profile", Task("GENLOCK  profile", "2.4"), Domain.AV, Tool.LOOKUP, "corrected-mode"),
        expected("technical_alias", Task("blue sync tab"), Domain.AV, Tool.LOOKUP, "fixture-ui"),
        expected("technical_alias_detail", Task("blue sync tab setup"), Domain.AV, Tool.LOOKUP, "fixture-ui"),
        expected("technical_alias_standby", Task("blue sync tab standby"), Domain.AV, Tool.LOOKUP, "fixture-ui"),
        expected("archival_specialist", Task("capsule attribution"), Domain.HISTORY, Tool.LOOKUP, "programme"),
        expected("archival_specialist_details", Task("capsule attribution opening"), Domain.HISTORY, Tool.LOOKUP, "programme"),
        expected("archival_specialist_diacritic", Task("capsule attribution Elia"), Domain.HISTORY, Tool.LOOKUP, "programme"),
        expected("procedure_version", Task("SDI checklist", "9.0"), Domain.AV, Tool.PROCEDURE, "procedure",
                 status="verified_procedure_candidate"),
        expected("style_unverified_word", Task("editorial scene", candidate="The operator confirmed the outcome."),
                 Domain.JOURNALISM, Tool.LOOKUP, status="response_requires_revision"),
        expected("style_approved_source", Task("editorial scene", candidate=source["editorial"]),
                 Domain.JOURNALISM, Tool.LOOKUP, "editorial"),
        expected("base_ndi", Task("NDI bridge"), Domain.AV, Tool.LOOKUP, "normal-ndi"),
        expected("base_ndi_denies_invention", Task("NDI bridge", candidate="The bridge runs at 240 Hz."),
                 Domain.AV, Tool.LOOKUP, status="unsupported_candidate"),
        expected("procedure_wrong_version", Task("SDI checklist", "10.0"), Domain.AV, Tool.LOOKUP, status="missing_evidence"),
        expected("unknown_specialist", Task("unclassified experimental topic"), None, None, status="specialist_unresolved"),
        expected("quote_exact", Task("interview quote", candidate="Only the rehearsal used a feedback loop."),
                 Domain.JOURNALISM, Tool.QUOTE, "interview", status="literal_quote_candidate",
                 answer="Only the rehearsal used a feedback loop."),
        expected("quote_exact_substring", Task("interview quote artist", candidate="the rehearsal used"),
                 Domain.JOURNALISM, Tool.QUOTE, "interview", status="literal_quote_candidate", answer="the rehearsal used"),
        expected("quote_fabricated", Task("interview quote", candidate="The installation went live at noon."),
                 Domain.JOURNALISM, Tool.QUOTE, status="quote_mismatch"),
    ]
    for i, (frames, fps, denominator, result) in enumerate((
        (1, 25, 1, "1/25 s"), (3, 60, 1, "1/20 s"), (2, 60000, 1001, "1001/30000 s"),
        (0, 60, 1, "0 s"), (7, 24, 1, "7/24 s"),
    )):
        table.append(expected(f"frame_calculation_{i}", Task("frame delay", frames=frames, fps_numerator=fps,
                                                             fps_denominator=denominator),
                              Domain.AV, Tool.FRAME_DELAY, status="estimated_from_inputs", answer=result))
    return tuple(table)


def demonstrate(root: Path) -> dict:
    with DecisionJournal(root, reviewers=REVIEWERS, clock=lambda: NOW) as journal:
        intake = FeedbackMemory(journal, SCOPE, "fixture-operator")
        reviewer = FeedbackMemory(journal, SCOPE, "fixture-editor")
        mapping = {sample.name: admit(journal, sample) for sample in SAMPLES}
        ids = tuple(sorted(mapping.values()))
        for i in range(3):
            intake.observe(Observation(stable_id("observation", str(i)), stable_id("case", str(i % 2)),
                                       "genlock-profile", ObservationKind.ERROR))
        intake.observe(Observation(stable_id("gap"), stable_id("unknown"), "source-unavailable", ObservationKind.GAP))
        rules = corrections(mapping)
        approvals = tuple(reviewer.review(intake.propose(rule, Origin.MODEL if position == 0 else Origin.HUMAN,
                                                            issue="genlock-profile" if position == 0 else None),
                                          Verdict.ACCEPTED, previous=None, reason="Reviewed synthetic test rule")
                          for position, rule in enumerate(rules))
        rejected = intake.propose(Rule(Kind.ROUTE, "capsule attribution", Domain.AV.value), Origin.MODEL)
        reviewer.review(rejected, Verdict.REJECTED, previous=None, reason="Wrong specialty for the reviewed fixture")
        disputed = intake.propose(Rule(Kind.CONVENTION, "reported", "confirmed"), Origin.HUMAN)
        reviewer.review(disputed, Verdict.DISPUTED, previous=None, reason="Different sourcing conventions")
        successor = reviewer.snapshot(approvals, parent=None)
        with intake.views(ids, (None, successor)) as (before, after):
            report = replay(before, after, cases(mapping))
        reviewer.activate(successor, previous=None, reason="Validated against synthetic repeated tasks")
        addressed = reviewer.status(ids)["issues"]
        task = Task("Genlock profile", "2.4")
        with intake.views(ids) as (active,), local_retrieval(active) as index:
            applied = run(active, task, index)
        journal.withdraw_source(key("source-corrected-mode"), reviewer="fixture-editor", reason="Synthetic source withdrawal")
        with intake.views(ids) as (active,), local_retrieval(active) as index:
            revoked = run(active, task, index)
        reviewer.activate(None, previous=successor, reason="Rollback to baseline during investigation", rollback=True)
        with intake.views(ids) as (active,), local_retrieval(active) as index:
            reverted = run(active, task, index)
        observed = reviewer.status(ids)
        if applied.binding != mapping["corrected-mode"] or revoked.answer is not None or reverted.binding != mapping["old-mode"]:
            raise ValueError("feedback_regression")
        return {"synthetic": True, **report, "withdrawal_status": revoked.status, "rollback_status": reverted.status,
                "rollback_excluded_withdrawn_evidence": reverted.binding != applied.binding,
                "recurring_patterns": sum(issue["recurring"] for issue in observed["issues"]),
                "patterns_linked_while_active": sum(issue["status"] == "active_feedback_linked" for issue in addressed),
                "knowledge_gaps": sum(issue["kind"] == ObservationKind.GAP for issue in observed["issues"])}


if __name__ == "__main__":
    with TemporaryDirectory(prefix="vjsmag-feedback-") as folder:
        print(json.dumps(demonstrate(Path(folder)), indent=2, sort_keys=True))
