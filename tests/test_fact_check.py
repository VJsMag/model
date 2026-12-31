"""Offline adversarial checks for audiovisual journalism and claim extraction."""

from dataclasses import asdict, replace
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from vjsmag.desk_io import json_record
from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.fact_check import Assertion, Comparison, Status, render_report, review_draft
from vjsmag.fact_claims import DateReport, DateRole, Facet, Measurement, Quantity, Span, Unit
from vjsmag.fact_extract import DraftText, extract_claims, main, numeric_literals
from vjsmag.fact_io import load_input, parse_input
from vjsmag.fact_fixtures import (
    CASES, LATENCY, NOW, REVIEW_URL, REVIEWER, VIEW, FixtureDesk, Source, blind_packets, reports,
)
from vjsmag.lineage import Confidence, Finding, Review, SourceKind, SourceRevision
from vjsmag.rights import Use

BY_ID = {case.id: case for case in CASES}


@pytest.fixture(scope="module")
def all_reports():
    return {report.draft_id: report for report in reports()}


@pytest.fixture
def local(tmp_path):
    with DecisionJournal(tmp_path / "private", reviewers={
        REVIEWER: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS}),
    }, clock=lambda: NOW) as journal:
        yield FixtureDesk(journal)


@pytest.mark.parametrize("case", CASES, ids=lambda item: item.id)
def test_adversarial_editor_reports(case, all_reports):
    report = all_reports[case.id]
    finding, = report.findings
    assert report.status == "editorial_review_required"
    assert finding.status is case.status
    assert finding.candidate.original == case.body
    assert finding.discrepancy and finding.suggested_verification
    assert report.draft_digest and not report.stale_assertions
    if case.status in {Status.CONTRADICTED, Status.INSUFFICIENT, Status.VERSION_LIMITED, Status.INTERPRETATION}:
        assert finding.unresolved_questions
    if case.status in {Status.SUPPORTED, Status.CONTRADICTED, Status.VERSION_LIMITED}:
        assert finding.evidence
        assert all(item.citation.locator.anchor and item.citation.source.revision for item in finding.evidence)


def test_atomic_unicode_offsets_cover_exact_source_draft_text():
    literal = "Français — 59.94 fps; c’est précis."
    body = f"Dr. Alba said “{literal}”\nFixture Studio v3.2.1 decodes AV1 and it generates MIDI.\nThe card has 8 GiB; the render runs at 60 fps."
    draft = DraftText("draft", "r1", body)
    first, a, b, c, d = extract_claims(draft)
    assert first.span.get(body) == first.original
    assert [span.get(body) for span in first.quotations] == [literal]
    assert first.facets[0] is Facet.QUOTE and not first.quantities
    assert a.versions == ("3.2.1",) and Facet.CODEC in a.facets and Facet.PROTOCOL in b.facets
    assert a.sentence == b.sentence and a.span.end <= b.span.start
    assert c.quantities[0].span.get(body) == "8 GiB"
    assert d.quantities[0].span.get(body) == "60 fps"
    assert all(item.span.get(body) == item.original for item in (a, b, c, d))
    assert extract_claims(draft) == extract_claims(draft)
    assert all(before.id != after.id for before, after in zip(extract_claims(draft), extract_claims(replace(draft, revision="r2"))))


def test_number_scan_does_not_match_thousands_or_unrelated_dimensions():
    assert not numeric_literals("-12 ms; 1,000 ms; 1/0 fps.")
    assert Quantity("125", Unit.MBYTES_PS).normalized == Quantity("1000", Unit.MBPS).normalized
    assert Quantity("8", Unit.GB).normalized != Quantity("8", Unit.GIB).normalized
    assert Quantity("60", Unit.FPS).normalized != Quantity("60", Unit.HZ).normalized
    assert Quantity("12", Unit.MS).normalized == Quantity("0.012", Unit.S).normalized
    with pytest.raises(ValueError, match="method_statistic_and_runs"):
        replace(LATENCY, value=Measurement(Quantity("12", Unit.MS), None, None, None))


def test_output_keeps_translation_and_original_separate(all_reports):
    good = all_reports["reviewed-translation"].findings[0].evidence[0]
    assert good.original_locale == "pt"
    assert good.original_excerpt == "Atrasei a imagem por uma batida."
    assert good.translation_locale == "en"
    assert good.translated_excerpt == "I delayed the image by one beat."
    assert good.translator == "fixture-translator"
    rendered = render_report(all_reports["reviewed-translation"])
    assert "Original (pt)" in rendered and "Reviewed translation (en, fixture-translator)" in rendered
    withheld = all_reports["translation-view-limited"].findings[0].evidence[0]
    assert withheld.original_excerpt == good.original_excerpt
    assert withheld.translated_excerpt is None
    private = all_reports["view-only-quotation"].findings[0].evidence[0]
    assert private.original_excerpt is None and private.translated_excerpt is None


def _draft(case):
    draft = DraftText(case.id, "r1", case.body)
    return draft, Assertion(extract_claims(draft)[0].id, case.claim)


def _review(local, draft, assertions, notes, *, scope=VIEW, quotes=None, translations=None):
    return review_draft(draft, assertions, notes, local.journal, scope, local.view,
                        quote_requests=local.quote if quotes is None else quotes,
                        translation_requests=local.translate if translations is None else translations)


def test_draft_edits_invalidate_old_candidate_bindings(local):
    case = BY_ID["correct-edition-programme"]
    note = local.add(case, 1, case.source_rows[0])
    draft, binding = _draft(case)
    assert _review(local, draft, (binding,), (note,)).findings[0].status is Status.SUPPORTED
    amended = replace(draft, revision="r2", body=draft.body.replace("2026-08-24", "2026-08-25"))
    changed = _review(local, amended, (binding,), (note,))
    assert changed.stale_assertions == (binding.candidate_id,)
    assert changed.findings[0].status is Status.INSUFFICIENT
    new_binding = replace(binding, candidate_id=extract_claims(amended)[0].id)
    assert "explicit draft dates" in _review(local, amended, (new_binding,), (note,)).findings[0].discrepancy


def test_binding_cannot_hide_a_literal_quote(local):
    case = BY_ID["documented-visual-credit"]
    note = local.add(case, 1, case.source_rows[0])
    draft = DraftText("quoted-credit", "r1", "The 2026 edition credits Lumen, who said “I did the visuals.”")
    claim = Assertion(extract_claims(draft)[0].id, case.claim)
    result = _review(local, draft, (claim,), (note,)).findings[0]
    assert result.status is Status.INSUFFICIENT
    assert "exact quotation binding" in result.discrepancy


def test_exact_evidence_id_is_required_even_at_same_url(local):
    case = BY_ID["documented-release"]
    found = local.add(case, 1, case.source_rows[0])
    wrongly_bound = local.add(case, 2, replace(case.source_rows[0], excerpt="A separate publication at the same URL."),
                              evidence_for_review=found.evidence_id)
    draft, claim = _draft(case)
    withheld = _review(local, draft, (claim,), (wrongly_bound,)).findings[0]
    assert withheld.status is Status.INSUFFICIENT
    assert not withheld.evidence
    assert _review(local, draft, (claim,), (found,)).findings[0].evidence[0].citation.reference == REVIEW_URL


def test_stale_review_and_withdrawn_view_recheck_without_disclosing_passage(local):
    case = BY_ID["literal-interview"]
    note = local.add(case, 1, case.source_rows[0])
    draft, claim = _draft(case)
    first = _review(local, draft, (claim,), (note,)).findings[0]
    assert first.status is Status.SUPPORTED
    revision = first.evidence[0].citation.source
    local.journal.withdraw_grant(f"{case.id}-1-quote", reviewer=REVIEWER, reason="Fictional quote grant revoked.")
    latest = _review(local, draft, (claim,), (note,)).findings[0]
    assert latest.status is Status.SUPPORTED and latest.evidence[0].original_excerpt is None
    local.journal.withdraw_source(revision, reviewer=REVIEWER, reason="Fictional source withdrawn.")
    refreshed = _review(local, draft, (claim,), (note,)).findings[0]
    assert refreshed.status is Status.INSUFFICIENT and not refreshed.evidence


def test_mixed_destination_and_wrong_use_do_not_authorize(local):
    case = BY_ID["literal-interview"]
    note = local.add(case, 1, case.source_rows[0])
    draft, claim = _draft(case)
    outside = replace(VIEW, platform="another-desk")
    result = _review(local, draft, (claim,), (note,), scope=outside).findings[0]
    assert result.status is Status.INSUFFICIENT and not result.evidence
    with pytest.raises(ValueError, match="private_view"):
        _review(local, draft, (claim,), (note,), scope=replace(VIEW, use=Use.INDEX))
    wrong = {key: replace(request, scope=replace(request.scope, article_ref="another-revision")) for key, request in local.quote.items()}
    allowed_comparison = _review(local, draft, (claim,), (note,), quotes=wrong).findings[0]
    assert allowed_comparison.status is Status.SUPPORTED
    assert allowed_comparison.evidence[0].original_excerpt is None


def test_superseded_source_and_divergent_source_metadata(local):
    case = BY_ID["documented-codec"]
    note = local.add(case, 1, case.source_rows[0])
    draft, claim = _draft(case)
    current = _review(local, draft, (claim,), (note,)).findings[0]
    key = current.evidence[0].citation.source
    local.journal.add_source(SourceRevision(
        replace(key, revision="r2"), REVIEW_URL, SourceKind.OFFICIAL_DOCUMENTATION, "Fictional source", "a" * 64, "en",
        product_version="9.9.9", supersedes="r1",
    ), reviewer=REVIEWER, reason="Fictional release correction.")
    assert _review(local, draft, (claim,), (note,)).findings[0].status is Status.INSUFFICIENT


def test_competing_annotation_reviews_remain_unresolved(local):
    case = BY_ID["correct-edition-programme"]
    note = local.add(case, 1, case.source_rows[0])
    counter = local.add(case, 2, case.source_rows[0])
    local.journal.add_review(Review(
        "synthetic-contrary", note.claim().key, counter.evidence_id, Finding.CONTRADICTS, Confidence.HIGH,
        "Fictional contrary finding requiring editor reconciliation.",
    ), reviewer=REVIEWER)
    draft, claim = _draft(case)
    assessment = _review(local, draft, (claim,), (note, counter)).findings[0]
    assert assessment.status is Status.INSUFFICIENT
    assert {item.comparison for item in assessment.evidence} == {Comparison.DISPUTED, Comparison.MATCH}


def test_manufacturer_source_cannot_establish_independent_test(local):
    case = BY_ID["exact-unit-conversion"]
    note = local.add(case, 1, Source(case.source_rows[0].prop, "The manufacturer claims 12 ms for the fixture setup.",
                                    authority=SourceKind.MANUFACTURER))
    draft, claim = _draft(case)
    assessment = _review(local, draft, (claim,), (note,)).findings[0]
    assert assessment.status is Status.INSUFFICIENT
    assert assessment.evidence[0].comparison is Comparison.AUTHORITY


def test_editor_extraction_cli_and_bounds(tmp_path, capsys):
    path = tmp_path / "draft.txt"
    path.write_text("A synthetic output runs at 60 fps.\n", encoding="utf-8")
    assert main([str(path), "--id", "fixture", "--revision", "r1"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["candidates"][0]["quantities"][0]["quantity"] == {"magnitude": "60", "unit": "fps"}
    path.write_bytes(b"\xff")
    with pytest.raises(SystemExit) as failure:
        main([str(path), "--id", "fixture", "--revision", "r1"])
    assert failure.value.code == 2
    assert capsys.readouterr().err == "fact_candidate_input_invalid\n"
    with pytest.raises(ValueError, match="fact_candidate_limit"):
        extract_claims(DraftText("fixture", "r1", "A test ran.\n" * 257))
    with pytest.raises(ValueError, match="outside_text"):
        Span(0, 20).get("small")


def test_fixture_blind_review_packets_keep_expected_outcomes_separate():
    packet = blind_packets()
    assert len(packet["packets"]) >= 20
    assert all(set(item) == {"id", "review"} for item in packet["packets"])
    assert all("editorial review required" in item["review"].lower() for item in packet["packets"])
    record = json.dumps(packet)
    assert '"expected":' not in record and '"false_support":' not in record
    assert "invented-quotation-1" not in record


def test_private_packet_schema_round_trips_and_confers_no_review(tmp_path, local):
    schema_path = Path(__file__).resolve().parents[1] / "contracts" / "fact-check.schema.json"
    schema = json.loads(schema_path.read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    for case in CASES:
        draft, assertion = _draft(case)
        doc = {"schema_version": 1, "draft": asdict(draft), "assertions": [asdict(assertion)], "annotations": []}
        assert validator.is_valid(json.loads(json_record(doc)))
        assert parse_input(json_record(doc).encode()).assertions == (assertion,)
    case = BY_ID["reviewed-translation"]
    draft, assertion = _draft(case)
    annotation = local.add(case, 1, case.source_rows[0])
    body = {"schema_version": 1, "draft": asdict(draft), "assertions": [asdict(assertion)],
            "annotations": [asdict(annotation)]}
    encoded = json_record(body)
    assert validator.is_valid(json.loads(encoded))
    filename = tmp_path / "packet.json"
    filename.write_text(encoded, encoding="utf-8")
    packet = load_input(filename)
    assert packet.draft == draft and packet.annotations == (annotation,)
    without_grants = review_draft(packet.draft, packet.assertions, packet.annotations, local.journal, VIEW, {})
    assert without_grants.findings[0].status is Status.INSUFFICIENT
    with pytest.raises(ValueError, match="invalid_fact_input"):
        parse_input(encoded.replace('"schema_version":1', '"schema_version":1,"schema_version":1').encode())
    with pytest.raises(ValueError, match="invalid_fact_input"):
        parse_input(json_record({**body, "approved": True}).encode())


def test_compound_compatibility_and_multiple_measurements_require_separate_checks(local):
    for fixture_id, body, problem in (
        ("documented-codec", "Studio v3.2.1 decodes AV1 and HEVC in MKV.", "multiple codecs"),
        ("protocol-profile-and-direction", "The fixture sends NDI and ST 2110.", "multiple protocols"),
        ("exact-unit-conversion", "The test measured median latency at 0.012 s and 25 ms.", "more than one value"),
    ):
        case = BY_ID[fixture_id]
        note = local.add(case, 1, case.source_rows[0])
        draft = DraftText(case.id, "r1", body)
        claim = Assertion(extract_claims(draft)[0].id, case.claim)
        assessment = _review(local, draft, (claim,), (note,)).findings[0]
        assert assessment.status is Status.INSUFFICIENT
        assert problem in assessment.discrepancy


def test_advance_programme_cannot_verify_future_occurrence(local):
    case = BY_ID["correct-edition-programme"]
    scheduled = case.claim.value
    assert isinstance(scheduled, DateReport)
    occurrence = replace(case.claim, value=replace(scheduled, role=DateRole.OCCURRED))
    draft = DraftText(case.id, "r1", "Fixture Festival took place from 2026-08-21 through 2026-08-24.")
    asserted = Assertion(extract_claims(draft)[0].id, occurrence)
    note = local.add(case, 1, Source(occurrence, "The 2026 programme lists 2026-08-21 through 2026-08-24."))
    assessment = _review(local, draft, (asserted,), (note,)).findings[0]
    assert assessment.status is Status.INSUFFICIENT
    assert assessment.evidence[0].comparison is Comparison.PASSAGE
