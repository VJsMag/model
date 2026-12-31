from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from vjsmag.decision_journal import Citation, DecisionJournal, EvidenceBinding, WorkstationEvidence
from vjsmag.evidence import stable_id
from vjsmag.lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord, Finding,
    RevisionKey, Review, SourceKind, SourceRevision,
)
from vjsmag.long_context import Facet, Reference, Request, assemble
from vjsmag.long_context_benchmark import evaluate, fixtures
from vjsmag.long_documents import LayoutMark, Location, Page, segment
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, Use
from vjsmag.workstation import main
from vjsmag.workstation_files import atomic_write, config, json_private
from vjsmag.workstation_store import initialize, rebuild


def key(name):
    return RevisionKey("long-context-test", name, "synthetic-r1")


def evidence(name, source, *, statement=None, limitations=None, version=None):
    item, = segment((Page(7, source),), markdown=True)
    return WorkstationEvidence(
        stable_id(name), key(name), version, statement or item.passage, item.passage,
        Citation(stable_id("citation", name), key("source-" + name), "urn:fixture:" + name,
                 sha256(source.encode()).hexdigest(), item.locator, SourceKind.OFFICIAL_DOCUMENTATION),
        limitations,
    )


def test_pages_sections_paragraphs_and_complete_tables_roundtrip():
    first = "# Entrées\r\n\r\n## Fréquence\r\n\r\nConservar 59,94 Hz sólo en modo X.\r\n"
    second = ("| Modèle | Débit | Restriction |\r\n| --- | --- | --- |\r\n"
              "| V-11 | 3 Gb/s | Port A seulement |\r\n\r\nEsta nota no traduce el original.\r\n")
    excerpts = segment((Page(3, first), Page(5, second)), markdown=True)
    assert [item.locator.page for item in excerpts] == [3, 5, 5]
    assert [item.location.paragraph for item in excerpts] == [1, None, 1]
    assert [item.location.table for item in excerpts] == [None, 1, None]
    for item in excerpts:
        page = first if item.locator.page == 3 else second
        assert item.passage == page[item.locator.start:item.locator.end]
        assert [node.title for node in item.location.sections] == ["Entrées", "Fréquence"]
        assert Location.from_locator(item.locator) == item.location
    assert excerpts[1].passage.endswith("Port A seulement |\r\n")
    assert excerpts[1].passage.startswith("| Modèle")


def test_explicit_pdf_layout_and_false_markdown_headings():
    drawing = "Tables and Methods\n\nMode   Frames\n1      60\n\nEnd note.\n"
    table = drawing.index("Mode")
    end = drawing.index("\n\n", table) + 1
    tagged = Page(8, drawing, (LayoutMark(0, drawing.index("\n") + 1, "Tables and Methods", 1),
                               LayoutMark(table, end, "Table 9")))
    marked, note = segment((tagged,))
    assert marked.location.label == "Table 9" and marked.location.table == 1
    assert marked.passage == drawing[table:end]
    assert note.location.sections == marked.location.sections
    fenced, paragraph = segment((Page(None, "# A\n\n~~~text\n# printed fragment\n~~~\n\nEnd."),), markdown=True)
    assert "# printed fragment" in fenced.passage and paragraph.location.sections[0].title == "A"
    with pytest.raises(ValueError, match="invalid_layout_range"):
        segment((replace(tagged, layout=(LayoutMark(1, end, "bad"),)),))
    with pytest.raises(ValueError, match="invalid_page_order"):
        segment((Page(8, "one"), Page(8, "two")))


def test_comparison_exact_version_and_conflicting_reviewed_statements():
    a = evidence("a", "# CLOCK\n\nAt 59.94 Hz use reference alpha.\n", version="2.1",
                 limitations="External oscillator only.")
    b = evidence("b", "# CLOCK\n\nAt 60 Hz use reference beta.\n", version="2.0")
    f = Facet("clock", "clock reference")
    mismatch = assemble((a, b), Request((f,)))
    assert mismatch.status == "abstain" and mismatch.facets[0].status == "version_scope_required"
    comparison = assemble((b, a), Request((replace(f, compare_versions=True),)))
    assert comparison.facets[0].status == "version_comparison"
    payload = json.loads(comparison.context)
    assert {row["version"] for row in payload["excerpts"]} == {"2.0", "2.1"}
    assert any(row["limitations"] == "External oscillator only." for row in payload["excerpts"])
    mismatch = assemble((a, replace(b, version="2.1")), Request((replace(f, version="2.1"),)))
    assert mismatch.context is None and mismatch.facets[0].status == "differing_reviewed_statements"


def test_references_require_current_exact_targets_and_bound_cycles():
    root = evidence("root", "# Scan\n\nOnly use the mode in this room. See Table 3.\n", version="2.1")
    anchor = "# Rates\n\n| Mode | Unit | Qualification |\n| --- | --- | --- |\n| one | Hz | 22 °C only |\n"
    table = evidence("table", anchor, version="2.1")
    other = evidence("other", anchor, version="2.0")
    facet = Facet("scan", "scan room")
    link = Reference(root.binding_id, table.binding_id, "Table 3")
    reverse = Reference(table.binding_id, root.binding_id, "condition")
    safe = assemble((root, table), Request((facet,), (reverse, link)))
    assert safe.facets[0].evidence_ids == (root.binding_id, table.binding_id)
    payload = json.loads(safe.context)
    assert payload["excerpts"][1]["passage"] == table.passage
    assert len(payload["references"]) == 2
    assert payload["facets"][0]["finding_ids"] == [root.binding_id]
    assert payload["facets"][0]["evidence_ids"] == [root.binding_id, table.binding_id]
    for collection, edges in (
        ((root, table), ()),
        ((root,), (link,)),
        ((root, other), (replace(link, target=other.binding_id),)),
        ((root, table, other), (link, replace(link, target=other.binding_id))),
    ):
        rejected = assemble(collection, Request((facet,), edges))
        assert rejected.context is None and rejected.facets[0].status == "unresolved_reference"


def test_budget_uses_entire_payload_and_never_partially_outputs_table():
    records, refs, cases = fixtures()
    case = cases[0]
    request = Request(case.facets, refs, 5500, 256)
    result = assemble(records, request)
    assert result.context is not None
    assert result.used == len(result.context.encode())
    blocked = assemble(records, replace(request, window=result.used + request.reserve - 1))
    assert blocked.status == "context_budget_exceeded" and blocked.context is None
    counted = []
    def tokens(serialized):
        counted.append(serialized)
        return 9
    token_result = assemble(records, replace(request, window=12, reserve=3), token_count=tokens)
    assert token_result.unit == "tokens" and token_result.used == 9
    assert counted == [result.context]
    field_size = sum(len(item.passage.encode()) for item in records)
    assert field_size > request.window * 5 and len(json.loads(result.context)["excerpts"]) == 2


def test_fits_equivalent_approved_passages_without_dropping_conditions():
    caption = "The slate is visible only in setup."
    same = {"statement": caption, "limitations": "Setup only."}
    long = evidence("long", "# Cue legend\n\n" + ("slate cue " * 480) + " during setup only.", **same)
    short = evidence("short", "# Slate cue\n\n" + caption, **same)
    req = Request((Facet("cue", "slate cue"),), window=2200, reserve=150)
    result = assemble((long, short), req)
    assert result.facets[0].ranked_ids[0] == long.binding_id
    assert result.facets[0].evidence_ids == (short.binding_id,)
    assert result.context and json.loads(result.context)["excerpts"][0]["limitations"] == "Setup only."


def test_end_to_end_workstation_withheld_review_conflict_and_revoked_quote(tmp_path, capsys, monkeypatch):
    tmp_path.chmod(0o700)
    root = tmp_path / "workspace-state"
    root.mkdir(mode=0o700)
    settings = {"schema": 1, "profile": "linux-cpu", "operator": "editor",
                "reviewers": {"editor": ["evidence", "rights"]}, "purpose": "internal-editorial",
                "territory": "CA", "article": None, "status_port": 8765}
    selected = config(settings)
    initialize(root, settings)
    part = evidence("private-fixture", "# FICTIONAL Device\n\nPort 7 operates only in fixture mode.\n")
    citation = part.citation
    source = SourceRevision(citation.source, citation.reference, citation.authority, "Synthetic fixture",
                            citation.snapshot_sha256, "en")
    claim = ClaimRevision(part.claim, "Port 7 operates only in fixture mode.", ClaimKind.FACT,
                          ClaimScope.TECHNICAL, limitations="No claim about earlier firmware.")
    primary = EvidenceRecord(EvidenceKey(source.key, "fixture", "operator", "test", 1, "evidence"),
                             citation.locator, part.passage)
    component = MediaRevision(key("media"), source.key, MediaKind.PUBLICATION, (), ("fixture-holder",))
    now = datetime.now(timezone.utc)
    with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
        journal.add_source(source, reviewer="editor")
        journal.add_claim(claim, reviewer="editor")
        citation_id = journal.add_evidence(primary, reviewer="editor")
        journal.add_review(Review("review", claim.key, citation_id, Finding.SUPPORTS, Confidence.HIGH,
                                  "Synthetic reviewed claim"), reviewer="editor")
        journal.add_media(component, reviewer="editor")
        for use in (Use.INDEX, Use.VIEW, Use.QUOTE):
            journal.add_grant(RightsGrant(f"permit-{use}", component.key, "fixture-holder", selected.scope(use),
                                         Consent.ALLOW, now - timedelta(days=1), now + timedelta(days=1),
                                         "fixture notice", "urn:fixture:rights"), reviewer="editor")
        binding = journal.bind_evidence(EvidenceBinding(claim.key, citation_id, component.key), reviewer="editor")
    rebuild(root, selected, (binding,), save_catalog=True)
    request = tmp_path / "request.json"
    atomic_write(request, {"schema": 1, "bindings": [binding], "facets": [
        {"name": "ports", "query": "FICTIONAL port 7", "version": None, "compare_versions": False},
    ], "references": [], "window_bytes": 4000, "reserve_bytes": 250})
    output = tmp_path / "pack.json"
    args = ["--root", str(root), "long-context", "--request", str(request), "--output"]
    assert main([*args, str(output)]) == 0
    packed = json_private(output)["excerpts"][0]
    assert packed["limitations"] == claim.limitations and packed["citation"]["evidence_id"] == citation_id
    assert packed["claim_kind"] == "fact"
    assert "fixture mode" not in capsys.readouterr().out
    with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
        contradiction = evidence("contradiction", "# Additional manual\n\nThe other version disables port 7.\n")
        alternate = SourceRevision(contradiction.citation.source, contradiction.citation.reference,
                                   contradiction.citation.authority, "Synthetic fixture",
                                   contradiction.citation.snapshot_sha256, "en")
        journal.add_source(alternate, reviewer="editor")
        other = journal.add_evidence(EvidenceRecord(
            EvidenceKey(alternate.key, "fixture", "operator", "test", 2, "alternative"),
            contradiction.citation.locator, contradiction.passage,
        ), reviewer="editor")
        journal.add_review(Review("contradiction", claim.key, other, Finding.CONTRADICTS, Confidence.HIGH,
                                  "Synthetic contradictory manual"), reviewer="editor")
    denied = tmp_path / "denied.json"
    assert main([*args, str(denied)]) == 4 and not denied.exists()
    with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
        journal.withdraw_review("contradiction", reviewer="editor", reason="Synthetic correction")

    def pack_then_revoke(approved, request):
        result = assemble(approved, request)
        assert result.status == "review_context"
        with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
            journal.withdraw_grant("permit-quote", reviewer="editor", reason="Synthetic rights withdrawal")
        return result

    monkeypatch.setattr("vjsmag.long_context_workstation.assemble", pack_then_revoke)
    assert main([*args, str(denied)]) == 4 and not denied.exists()


def test_benchmark_counts_and_no_model_dependency():
    report = evaluate(repeats=1)
    hierarchical = report["strategies"]["hierarchical"]
    baseline = report["strategies"]["fixed"]
    assert hierarchical["cases_passed"] == hierarchical["cases_total"] == 25
    assert hierarchical["hit_at_5"] > baseline["hit_at_5"]
    assert hierarchical["exact_passage_and_locator_ratio"] == 1



def test_unresolved_footnotes_and_dense_queries_abstain():
    footnote = evidence("marker", "# Node\n\nUse the visible trim only indoors.[^scope]\n")
    unresolved = assemble((footnote,), Request((Facet("node", "node trim"),)))
    assert not unresolved.context and unresolved.facets[0].status == "unresolved_reference"
    items = tuple(evidence(f"matches-{i}", f"# Node {i}\n\nUse the visible trim only indoors.\n") for i in range(26))
    crowded = assemble(items, Request((Facet("node", "node trim"),)))
    assert not crowded.context and crowded.facets[0].status == "narrow_query_required"


def test_mixed_facet_request_cannot_write_partial_context():
    record = evidence("noise", "# Timing\n\nThe controller triggers on the downbeat.\n")
    result = assemble((record,), Request((Facet("timing", "timing downbeat"), Facet("encoding", "codec timing"))))
    assert result.status == "abstain" and result.context is None
    assert [facet.status for facet in result.facets] == ["covered", "missing_evidence"]


def test_source_version_constrains_otherwise_unversioned_claim():
    manual = evidence("manual", "# Clock\n\nUse the input in legacy mode.", version=None)
    versioned = replace(manual, source_version="1.0")
    result = assemble((versioned,), Request((Facet("clock", "clock legacy", "1.0"),)))
    packed = json.loads(result.context)["excerpts"][0]
    assert packed["version"] == packed["source_version"] == "1.0"
    assert assemble((versioned,), Request((Facet("clock", "clock legacy", "4.0"),))).context is None
    with pytest.raises(ValueError, match="source_claim_version_mismatch"):
        assemble((replace(versioned, version="4.0"),), Request((Facet("clock", "clock legacy", "4.0"),)))
