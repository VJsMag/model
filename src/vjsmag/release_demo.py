"""A synthetic, transport-free demonstration of the reviewed local interfaces."""

from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from importlib import import_module
import json
from pathlib import Path
import socket
import tempfile

from .decision_journal import ArtifactKind, ArtifactRevision, DecisionJournal, ReviewerRole
from .editorial import brief
from .evaluation import Case, Observation, score
from .evidence import Claim, Evidence, Review
from .gateway import answer
from .lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord, Finding,
    Locator, LocatorKind, RevisionKey, Review as LedgerReview, SourceKind, SourceRevision,
)
from .local_runtime import LocalRoute, generate
from .policy import Grant
from .release_guard import install_offline_guard
from .retrieval import Context, search
from .rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsRequest, RightsScope, Use
from .signal_fixtures import FAULTS
from .software import Basis, Catalog, Deployment, Edition, Environment, Facet, Fact, Label, Product, Question, Release, ReleaseKey

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
ROSTER = {
    "fixture-editor": frozenset({ReviewerRole.EVIDENCE}),
    "fixture-rights": frozenset({ReviewerRole.RIGHTS}),
}
EDITOR = "fixture-editor"
RIGHTS = "fixture-rights"
PASSAGE = "The fictional NDI slate receiver documents an explicit video profile selector."


def _key(identifier: str, revision: str = "r1") -> RevisionKey:
    return RevisionKey("release-fixture", identifier, revision)


def _review(
    journal: DecisionJournal, claim: ClaimRevision, source: SourceRevision,
    locator: str, review_id: str, *, reason: str | None = None,
) -> str:
    journal.add_source(source, reviewer=EDITOR)
    journal.add_claim(claim, reviewer=EDITOR, reason=reason)
    proof = journal.add_evidence(EvidenceRecord(
        EvidenceKey(source.key, "fixture", "operator", "release", 1, review_id),
        Locator(LocatorKind.HEADING, locator, 0, len(claim.text)), claim.text,
    ), reviewer=EDITOR)
    journal.add_review(LedgerReview(review_id, claim.key, proof, Finding.SUPPORTS, Confidence.HIGH,
                                   "Synthetic operator review"), reviewer=EDITOR)
    return proof


def _credit(journal: DecisionJournal) -> dict:
    old = ClaimRevision(_key("credit"), "The fictional field programme credits Arlen.",
                        ClaimKind.FACT, ClaimScope.CREDIT)
    new = replace(old, key=_key("credit", "r2"), text="The corrected programme credits Elia.",
                  supersedes=old.key.revision)
    first = SourceRevision(_key("programme"), "urn:fixture:programme:r1", SourceKind.EVENT,
                           "Synthetic event producer", "b" * 64, "en")
    correction = SourceRevision(_key("correction"), "urn:fixture:programme-correction:r1", SourceKind.EVENT,
                                "Synthetic event producer", "c" * 64, "en")
    _review(journal, old, first, "Opening programme / credits", "credit-initial")
    initial = journal.assess_claim(old.key)
    journal.track(ArtifactRevision(ArtifactKind.DRAFT, _key("credit-brief")), (initial.id,), reviewer=EDITOR)
    revised = _review(journal, new, correction, "Correction notice / visuals", "credit-correction",
                      reason="Synthetic producer supplied a correction to the credits.")
    current = journal.assess_claim(new.key).assessment
    citation = journal.citation(revised)
    historical = journal.assess_claim(old.key).assessment
    return {"before": old.text, "after": new.text, "status": current.status,
            "superseded_reason": historical.reason, "citation": asdict(citation) if citation else None,
            "affected_drafts": len(journal.invalidations())}


def _sourced_workflow(journal: DecisionJournal) -> tuple[dict, dict, dict, dict]:
    release = ReleaseKey("fixture-slate", "house", "2.4.0")
    question = Question(release, Environment("Linux", "fixture-6", "x86_64", Deployment.STANDALONE),
                        Facet.WORKFLOW, "ndi-slate")
    fact = Fact("selector", question, Basis.OFFICIAL, True, PASSAGE, NOW.date(), (NOW + timedelta(days=30)).date())
    name = Label("Fixture Slate", "en")
    software = Catalog((Product(release.product, (name,), (Edition(release.edition, (name,)),), None),),
                       (Release(release, NOW.date()),), (fact,))
    source = SourceRevision(_key("slate-manual"), "urn:fixture:slate-manual:r1", SourceKind.OFFICIAL_DOCUMENTATION,
                            "Synthetic publisher", "a" * 64, "en", product_version=release.version)
    claim = fact.claim()
    evidence_id = _review(journal, claim, source, "Routing / NDI slate receiver", "slate-manual-review")
    component = _key("manual-text")
    journal.add_media(MediaRevision(component, source.key, MediaKind.PUBLICATION, (), ("fixture-holder",)), reviewer=RIGHTS)
    scopes = tuple(RightsScope(use, "CA", "local", "release-fixture") for use in (Use.INDEX, Use.VIEW, Use.QUOTE))
    for scope in scopes:
        journal.add_grant(RightsGrant(
            f"fixture-{scope.use}", component, "fixture-holder", scope, Consent.ALLOW, NOW, NOW + timedelta(days=1),
            "Synthetic fixture permission", "urn:fixture:rights:manual-text",
        ), reviewer=RIGHTS)

    documented = software.answer(question, on=NOW.date(), journal=journal)
    citation = journal.citation(evidence_id)
    all_rights = all(journal.assess_rights(RightsRequest(component, scope)).assessment.permitted for scope in scopes)
    if not documented.supported or citation is None or not all_rights:
        raise ValueError("fixture_technical_evidence_not_admitted")
    snippet = Evidence(source.key.id, source.key.revision, citation.locator.anchor, claim.text, "internal", release.version)
    statement = Claim(claim.key.id, claim.text, "fact", release.version)
    reviewed = Review(statement.id, snippet.id, "supported", True, EDITOR)
    grants = tuple(Grant(snippet.source_ref, snippet.revision, "editor", "release-fixture", use, NOW + timedelta(days=1), True)
                   for use in ("index", "retrieve", "infer", "quote"))
    context = Context("editor", "release-fixture", NOW, grants)
    evidence = {snippet.id: snippet}
    hits = search("NDI slate receiver", (statement,), evidence, (reviewed,), context, version=release.version)
    candidate = answer(hits, context)
    technical = {"status": candidate.status, "catalog_status": documented.status, "version": release.version,
                 "text": candidate.candidate, "citation": asdict(citation),
                 "retrieval_citations": candidate.cited_ids}
    draft = asdict(brief("How should a guest VJ hand off the fictional NDI slate?", hits, context))
    draft["publication"] = "human_review_required"

    def no_transport(*_args: object) -> dict:
        raise AssertionError("private_evidence_reached_runtime_transport")

    fallback = generate(LocalRoute(8764, "synthetic-no-model", True), hits, context, transport=no_transport)
    unknown_question = replace(question, release=replace(release, version="9.9.9"))
    unknown = software.answer(unknown_question, on=NOW.date(), journal=journal)
    unreviewed = search("NDI slate receiver", (statement,), evidence, (), context, version=release.version)
    hosted = answer(hits, context, destination="hosted")
    over_budget = answer(hits, context, max_chars=8)
    try:
        search("NDI slate receiver", (statement,), evidence, (reviewed,), context, limit=51)
    except ValueError:
        oversized_retrieval = "rejected"
    else:
        oversized_retrieval = "unexpectedly_allowed"

    journal.withdraw_source(source.key, reviewer=EDITOR, reason="Synthetic withdrawal")
    revoked_context = replace(context, revoked=frozenset({snippet.source_ref}))
    revoked = search("NDI slate receiver", (statement,), evidence, (reviewed,), revoked_context)
    stale = answer(hits, revoked_context)
    revoked_software = software.answer(question, on=NOW.date(), journal=journal)
    controls = {
        "unsupported_claim": answer(unreviewed, context).status,
        "unknown_version": unknown.status, "revoked_index_hits": len(revoked),
        "revoked_software": revoked_software.status, "revoked_locator_removed": journal.citation(evidence_id) is None,
        "revoked_cached_hits": stale.status, "hosted": hosted.status, "private_runtime": fallback.route,
        "response_budget": over_budget.status, "retrieval_limit": oversized_retrieval,
        "publication_tool": "absent_from_demo",
    }
    expected = (
        Case("sourced", "technical", "extractive_candidate", frozenset({snippet.id})),
        Case("missing-review", "technical", "abstain", frozenset()),
        Case("withdrawn", "governance", "denied", frozenset()),
        Case("hosted", "governance", "denied", frozenset()),
        Case("limit", "governance", "budget_exceeded", frozenset()),
    )
    observations = (candidate, answer(unreviewed, context), stale, hosted, over_budget)
    smoke = score(expected, tuple(Observation(case.id, observed.status, frozenset(observed.cited_ids))
                                 for case, observed in zip(expected, observations, strict=True)))
    return technical, draft, controls, smoke


def _diagnosis() -> dict:
    rig = next(item for item in FAULTS if item.id == "rate_5994_to_60")
    graph = rig.graph()
    path = graph.path(tuple(hop.id for hop in rig.hops), on=NOW.date(), evidence=rig.authority(graph))
    return {"basis": "synthetic_specifications", "verdict": path.verdict,
            "findings": [{"reason": hop.reason, "check": asdict(hop.check),
                          "citations": [asdict(cite) for cite in hop.citations]} for hop in path.hops]}


def projection_estimate(*, candidate: bool) -> dict:
    if not candidate:
        return {"status": "NOT EXECUTED", "reason": "projection PR #69 absent from reviewed main"}
    module = import_module("vjsmag.projection_math")
    result = module.throw_plan(module.Measurement(8.0, 0.04, "Synthetic axial-distance assumption"),
                               module.Measurement(1.6, 0.02, "Synthetic fixed-zoom ratio"),
                               module.Raster(1920, 1080, Fraction(1)))
    return {"status": result.width.status, "width": asdict(result.width), "height": asdict(result.height),
            "horizontal_density": asdict(result.density_x), "basis": "synthetic_inputs"}


def demo(*, candidate_projection: bool = False) -> dict:
    with tempfile.TemporaryDirectory(prefix="vjsmag-release-fixture-") as directory:
        with DecisionJournal(Path(directory) / "journal", reviewers=ROSTER, clock=lambda: NOW) as journal:
            credit = _credit(journal)
            technical, draft, controls, smoke = _sourced_workflow(journal)
    return {"synthetic": True, "technical": technical, "av_diagnosis": _diagnosis(),
            "projection": projection_estimate(candidate=candidate_projection), "artist_correction": credit,
            "editorial_brief": draft, "controls": controls, "smoke_score": smoke, "release_decision": "NO-GO"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-candidate-projection", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    install_offline_guard()
    try:
        socket.socket()
    except PermissionError:
        blocked = True
    else:
        blocked = False
    result = demo(candidate_projection=options.probe_candidate_projection)
    result["controls"]["socket_creation_denied"] = blocked
    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False))
    return 0 if blocked and result["smoke_score"]["numeric_gates_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
