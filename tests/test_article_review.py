"""Private article review, correction, translation and rights regression checks."""

from dataclasses import asdict, replace
from datetime import timedelta
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from vjsmag.article_fixtures import (
    ARTIST_NAMES, AUTHOR, COPY, EDITOR, FACT, NOW, OPERATORS, ORIGINAL, RENDITION, RESEARCH, RIGHTS, Fixture,
    journalist, replay_corrections,
)
from vjsmag.article_gate import HoldCode
from vjsmag.article_io import parse_package
from vjsmag.article_review import ArticleDesk, EditKind
from vjsmag.article_types import (
    Lane, OpenDecision, Pitch, ProtectedTerm, Stage, TextClaim, Vote, Workflow,
)
from vjsmag.desk_io import json_record
from vjsmag.fact_claims import Measurement, Quantity, Quote, Span, Unit
from vjsmag.lineage import SourceKind, SourceRevision
from vjsmag.rights import Consent, RightsGrant

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"


@pytest.fixture
def journal(tmp_path):
    with journalist(tmp_path / "private") as writer:
        yield writer


def _change(package, index, candidate, revision="r2", proposition=None):
    original = package.passages[index]
    claim = original.claims[0]
    updated = replace(original, candidate=candidate, claims=(
        TextClaim(Span(0, len(candidate)), claim.proposition if proposition is None else proposition),
    ))
    passages = (*package.passages[:index], updated, *package.passages[index + 1:])
    return replace(package, revision=revision, previous=package.digest, passages=passages)


def _accept(fixture, package, edit="change"):
    fixture.desk.propose_correction(package, edit_id=edit, reason="Fictional candidate update.", actor=AUTHOR)
    return fixture.desk.decide_correction(package.article, edit, Vote.ACCEPT, "Examine this in a fresh review.", actor=EDITOR)


@pytest.mark.parametrize("workflow", tuple(Workflow), ids=lambda workflow: workflow.value)
def test_all_six_recipes_reach_human_approved_private_review(journal, workflow):
    fixture = Fixture(journal, workflow)
    desk, package = fixture.desk, fixture.package
    before = desk.status(package.article, fixture.access, actor=EDITOR)
    assert before.stage is Stage.DRAFT and before.byline is None and before.pending_reviews
    assert fixture.sign() is Stage.APPROVED
    state = desk.status(package.article, fixture.access, actor=EDITOR)
    assert state.stage is Stage.APPROVED and not state.pending_reviews and not state.unresolved
    assert state.byline == OPERATORS[AUTHOR].display_name
    assert all(check.citations and check.holds == () for check in state.checks)
    preview = desk.preview(package.article, fixture.access, actor=EDITOR)
    assert preview.startswith("PRIVATE EDITORIAL PREVIEW\n")
    assert "SEO suggestions for review" in preview
    assert "Confirmed human byline · Inês Fixture" in preview
    assert all(row.candidate in preview for row in package.passages)
    if workflow is Workflow.INTERVIEW:
        assert ORIGINAL in preview and RENDITION in preview
        assert f"Speaker · {ARTIST_NAMES['fixture-maria']}" in preview
    if workflow is Workflow.PROFILE:
        assert "Alternative text · A fictional" in preview
    if workflow is Workflow.PRODUCT:
        assert "Disclosure ·" in preview


def test_research_and_roles_are_explicit(journal):
    fixture = Fixture(journal)
    article = "separate-pitch"
    package = replace(fixture.package, article=article)
    access = replace(fixture.access, scope=replace(fixture.scope, article_ref=article))
    desk = fixture.desk
    desk.open_pitch(Pitch(article, Workflow.GUIDE, "Fictional pitch", "A distinct research handoff."), actor=AUTHOR)
    assert desk.status(article, access, actor=EDITOR).stage is Stage.PITCH
    with pytest.raises(ValueError, match="requires_research"):
        desk.submit_draft(package, actor=AUTHOR)
    with pytest.raises(PermissionError, match="operator"):
        desk.begin_research(article, "Private source access still needs checking.", actor="generated-account")
    desk.begin_research(article, "Review the permitted fixture.", actor=RESEARCH)
    assert desk.status(article, access, actor=EDITOR).stage is Stage.RESEARCH
    desk.submit_draft(package, actor=AUTHOR)
    with pytest.raises(PermissionError, match="scope"):
        desk.status(article, fixture.access, actor=EDITOR)
    with pytest.raises(ValueError, match="requires_all_current_reviews"):
        desk.approve(article, package.digest, access, approval_id="no-review", actor=EDITOR)
    with pytest.raises(PermissionError, match="operator"):
        desk.confirm_byline(article, package.digest, actor=EDITOR)


def test_material_paraphrase_and_source_overlap_both_block_approval(journal):
    fixture = Fixture(journal)
    original = fixture.package
    assert fixture.sign() is Stage.APPROVED
    prop = original.passages[2].claims[0].proposition
    assert isinstance(prop.value, Measurement)
    false_prop = replace(prop, value=replace(prop.value, reading=Quantity("120", Unit.MS)))
    misleading = _change(original, 2, "The recorded median delay was 120 ms in the fixture.", proposition=false_prop)
    _accept(fixture, misleading)
    state = fixture.desk.status(original.article, fixture.access, actor=EDITOR)
    assert state.stage is Stage.INVALIDATED
    assert HoldCode.CLAIM in state.checks[2].holds
    fixture.desk.begin_review(original.article, misleading.digest, actor=AUTHOR)
    with pytest.raises(ValueError, match="evidence_or_rights_blocked"):
        fixture.desk.record_review(original.article, misleading.digest, "passage-3", Lane.FACT, Vote.ACCEPT,
                                   "Fictional unsupported paraphrase.", fixture.access, review_id="bad-paraphrase", actor=FACT)
    copied = _change(misleading, 2, "A bench observer logged a 12 ms median delay across 24 matched timing runs.",
                     revision="r3", proposition=prop)
    _accept(fixture, copied, edit="copying")
    status = fixture.desk.status(original.article, fixture.access, actor=EDITOR)
    assert HoldCode.OVERLAP in status.checks[2].holds
    assert copied.passages[2].candidate not in fixture.desk.preview(original.article, fixture.access, actor=EDITOR)


def test_rejected_translation_preserves_original_and_safe_preview(journal):
    fixture = Fixture(journal, Workflow.INTERVIEW)
    current = fixture.package
    fixture.sign()
    prop = current.passages[1].claims[0].proposition
    assert isinstance(prop.value, Quote)
    incorrect = "Julia Davila interrupted the texture."
    changed = _change(current, 1, f"“{incorrect}”", proposition=replace(prop, value=replace(prop.value, literal=incorrect)))
    proposal = fixture.desk.propose_correction(changed, edit_id="bad-translation", reason="Fictional translation proposal.",
                                                actor=AUTHOR)
    assert proposal.passages == ("passage-2",)
    difference, = fixture.desk.correction_diff(current.article, proposal.id, fixture.access, actor=EDITOR)
    assert difference.display_withheld and not difference.lines
    rejected = fixture.desk.decide_correction(current.article, proposal.id, Vote.REJECT,
                                               "Meaning and accented name changed.", actor=EDITOR)
    assert rejected.outcome is Vote.REJECT
    assert rejected.review_reason == "Meaning and accented name changed."
    state = fixture.desk.status(current.article, fixture.access, actor=EDITOR)
    assert state.stage is Stage.APPROVED and state.revision_digest == current.digest
    preview = fixture.desk.preview(current.article, fixture.access, actor=EDITOR)
    assert ORIGINAL in preview and RENDITION in preview
    assert incorrect not in preview


def test_missing_diacritics_and_invented_dialogue_are_withheld(journal):
    fixture = Fixture(journal, Workflow.INTERVIEW)
    original = fixture.package
    prop = original.passages[1].claims[0].proposition
    assert isinstance(prop.value, Quote)
    text = "Julia Davila left the texture suspended."
    altered = _change(original, 1, f"“{text}”", proposition=replace(prop, value=replace(prop.value, literal=text)))
    _accept(fixture, altered)
    quote = fixture.desk.status(original.article, fixture.access, actor=EDITOR).checks[1]
    assert HoldCode.TRANSLATION in quote.holds and HoldCode.QUOTE in quote.holds
    assert quote.original_quotation is None and not quote.text_visible
    with pytest.raises(ValueError, match="protected_article_spelling"):
        ProtectedTerm("Júlia Dávila", "Julia Davila")


def test_view_does_not_confer_quote_or_translation_permission(journal):
    fixture = Fixture(journal, Workflow.INTERVIEW, quote=False)
    package = fixture.package
    check = fixture.desk.status(package.article, fixture.access, actor=EDITOR).checks[1]
    assert HoldCode.QUOTE_RIGHTS in check.holds
    assert HoldCode.TRANSLATION_RIGHTS in check.holds
    preview = fixture.desk.preview(package.article, fixture.access, actor=EDITOR)
    assert RENDITION not in preview and ORIGINAL not in preview
    assert "Candidate text withheld for review." in preview


def test_independent_translation_permission_is_required(journal):
    fixture = Fixture(journal, Workflow.INTERVIEW, translate=False)
    package = fixture.package
    check = fixture.desk.status(package.article, fixture.access, actor=EDITOR).checks[1]
    assert HoldCode.TRANSLATION_RIGHTS in check.holds
    assert HoldCode.QUOTE_RIGHTS not in check.holds
    assert not check.text_visible


def test_article_withdrawal_invalidates_approval_and_redacts_historical_diff(journal):
    fixture = Fixture(journal)
    original = fixture.package
    fixture.sign()
    altered = _change(original, 0, "The fixture mixer provides 12 documented input ports.")
    fixture.desk.propose_correction(altered, edit_id="wording", reason="Fictional alternate phrasing.", actor=AUTHOR)
    delta, = fixture.desk.correction_diff(original.article, "wording", fixture.access, actor=EDITOR)
    assert any(line.startswith("-The fixture mixer has") for line in delta.lines)
    assert any(line.startswith("+The fixture mixer provides") for line in delta.lines)
    journal.withdraw_source(fixture.source_keys[0], reviewer=EDITOR, reason="Fictional evidence was retracted.")
    state = fixture.desk.status(original.article, fixture.access, actor=EDITOR)
    assert state.stage is Stage.INVALIDATED and HoldCode.SOURCE in state.checks[0].holds
    assert not state.checks[0].citations
    hidden, = fixture.desk.correction_diff(original.article, "wording", fixture.access, actor=EDITOR)
    assert hidden.display_withheld and not hidden.lines
    preview = fixture.desk.preview(original.article, fixture.access, actor=EDITOR, revision_digest=original.digest)
    assert original.passages[0].candidate not in preview


def test_source_revision_replacement_invalidates_even_if_wording_is_unchanged(journal):
    fixture = Fixture(journal)
    fixture.sign()
    package = fixture.package
    source = fixture.source_keys[0]
    journal.add_source(SourceRevision(
        replace(source, revision="r2"), "https://articles.example.invalid/fixture", SourceKind.OFFICIAL_DOCUMENTATION,
        "Fictional corrected source", "f" * 64, "en", supersedes="r1",
    ), reviewer=EDITOR, reason="The fixture source issued a correction.")
    result = fixture.desk.status(package.article, fixture.access, actor=EDITOR)
    assert result.stage is Stage.INVALIDATED and result.pending_reviews
    assert result.checks[0].holds


def test_new_quote_grant_does_not_restore_prior_article_approval(journal):
    fixture = Fixture(journal, Workflow.INTERVIEW)
    assert fixture.sign() is Stage.APPROVED
    package = fixture.package
    journal.withdraw_grant(f"{package.article}-2-quote", reviewer=EDITOR, reason="Fictional quote grant expired early.")
    state = fixture.desk.status(package.article, fixture.access, actor=EDITOR)
    assert state.stage is Stage.INVALIDATED
    assert HoldCode.QUOTE_RIGHTS in state.checks[1].holds
    quote = fixture.quotes[fixture.source_keys[1]]
    journal.add_grant(RightsGrant(
        "replacement-article-quote", quote.component, "fictional-holder", quote.scope, Consent.ALLOW,
        NOW - timedelta(seconds=1), NOW + timedelta(days=1), "Fictional renewed grant", "Fictional permission",
    ), reviewer=EDITOR)
    state = fixture.desk.status(package.article, fixture.access, actor=EDITOR)
    assert state.stage is Stage.INVALIDATED
    assert state.checks[1].holds == () and state.pending_reviews


def test_unsupported_caption_and_unpermitted_asset_are_separate(journal):
    fixture = Fixture(journal, Workflow.PROFILE, image=False)
    old = fixture.package
    check = fixture.desk.status(old.article, fixture.access, actor=EDITOR).checks[2]
    assert HoldCode.IMAGE_RIGHTS in check.holds and HoldCode.CAPTION not in check.holds
    caption = replace(old.passages[2], claims=())
    reviewed = replace(old, revision="r2", previous=old.digest, passages=(*old.passages[:2], caption))
    _accept(fixture, reviewed)
    hidden = fixture.desk.status(old.article, fixture.access, actor=EDITOR).checks[2]
    assert HoldCode.CAPTION in hidden.holds and not hidden.text_visible
    assert "Console image by João Fixture." not in fixture.desk.preview(old.article, fixture.access, actor=EDITOR)


def test_wrong_media_or_destination_cannot_substitute_reproduction_grant(journal):
    fixture = Fixture(journal, Workflow.PROFILE)
    package = fixture.package
    image, request = next(iter(fixture.images.items()))
    wrong = replace(fixture.access, images={image: replace(request, scope=replace(request.scope, platform="another-desk"))})
    check = fixture.desk.status(package.article, wrong, actor=EDITOR).checks[2]
    assert HoldCode.IMAGE_RIGHTS in check.holds
    assert "Fictional two-deck console" not in fixture.desk.preview(package.article, wrong, actor=EDITOR)


def test_post_approval_edit_and_rollback_require_fresh_signoff(journal):
    fixture = Fixture(journal)
    current = fixture.package
    fixture.sign()
    amended = replace(current, revision="r2", previous=current.digest, title="Clearer fictional guide")
    correction = _accept(fixture, amended)
    assert correction.kind is EditKind.CORRECTION and correction.metadata == ("title",)
    change, = fixture.desk.correction_diff(current.article, correction.id, fixture.access, actor=EDITOR)
    assert change.passage == "article/title"
    assert any("Clearer fictional guide" in line for line in change.lines)
    assert fixture.desk.status(current.article, fixture.access, actor=EDITOR).stage is Stage.INVALIDATED
    with pytest.raises(ValueError, match="requires_all_current"):
        fixture.desk.approve(current.article, amended.digest, fixture.access, approval_id="stale", actor=EDITOR)
    assert fixture.sign(amended) is Stage.APPROVED
    historical = fixture.desk.preview(current.article, fixture.access, actor=EDITOR, revision_digest=current.digest)
    assert current.title in historical and "historical_revision" in historical
    back = fixture.desk.propose_rollback(current.article, current.digest, "r3", edit_id="restore",
                                        reason="Recover clearer historical wording.", actor=EDITOR)
    assert back.restores == current.digest
    fixture.desk.decide_correction(current.article, back.id, Vote.ACCEPT, "Restore as a new candidate.", actor=EDITOR)
    state = fixture.desk.status(current.article, fixture.access, actor=EDITOR)
    assert state.stage is Stage.INVALIDATED and state.byline is None
    assert state.revision == "r3" and state.revision_digest != current.digest


def test_simultaneous_corrections_are_bound_to_actual_current_revision(journal):
    fixture = Fixture(journal)
    package = fixture.package
    first = replace(package, revision="r2", previous=package.digest, title="First proposal")
    second = replace(package, revision="r3", previous=package.digest, title="Second proposal")
    desk = fixture.desk
    for id, candidate in (("first", first), ("second", second)):
        desk.propose_correction(candidate, edit_id=id, reason="Fictional candidate wording.", actor=AUTHOR)
    desk.decide_correction(package.article, "first", Vote.ACCEPT, "First proposal used.", actor=EDITOR)
    with pytest.raises(ValueError, match="no_longer_current"):
        desk.decide_correction(package.article, "second", Vote.ACCEPT, "Do not replace a newer revision.", actor=EDITOR)
    desk.decide_correction(package.article, "second", Vote.REJECT, "Base revision has changed.", actor=EDITOR)
    assert desk.status(package.article, fixture.access, actor=EDITOR).revision_digest == first.digest
    assert [row.outcome for row in desk.corrections(package.article, actor=EDITOR)] == [Vote.ACCEPT, Vote.REJECT]


def test_passage_rejection_and_open_choices_prevent_readiness(journal):
    fixture = Fixture(journal, decision=True)
    package = fixture.package
    assert fixture.desk.status(package.article, fixture.access, actor=EDITOR).unresolved == ("confirm-angle",)
    fixture.sign()
    desk = fixture.desk
    desk.record_review(package.article, package.digest, "passage-1", Lane.COPY, Vote.REJECT,
                       "The last copy decision was reopened by the editor.", fixture.access,
                       review_id="reopened-copy", actor=COPY)
    result = desk.status(package.article, fixture.access, actor=EDITOR)
    assert result.stage is Stage.INVALIDATED
    assert ("passage-1", Lane.COPY) in result.pending_reviews
    with pytest.raises(ValueError, match="requires_all_current"):
        desk.approve(package.article, package.digest, fixture.access, approval_id="bad-copy", actor=EDITOR)
    amended = replace(package, revision="r2", previous=package.digest, unresolved=(OpenDecision("scope", "Which audience is intended?"),))
    _accept(fixture, amended)
    assert desk.status(package.article, fixture.access, actor=EDITOR).unresolved == ("scope",)


def test_marked_preview_ignores_forged_byline_and_no_role_can_be_imported(journal):
    fixture = Fixture(journal)
    package = fixture.package
    raw = json_record({"schema_version": 1, "package": {**asdict(package), "byline": "An unverified name"}})
    with pytest.raises(ValueError, match="invalid_article_package_input"):
        parse_package(raw.encode())
    with pytest.raises(PermissionError, match="operator"):
        fixture.desk.confirm_byline(package.article, package.digest, actor=RIGHTS)
    candidate = _change(package, 0, "Written by An Unverified Name\nThe fixture mixer has 12 input ports.")
    _accept(fixture, candidate)
    mark = fixture.desk.status(package.article, fixture.access, actor=EDITOR)
    assert HoldCode.BYLINE in mark.checks[0].holds
    assert "An Unverified Name" not in fixture.desk.preview(package.article, fixture.access, actor=EDITOR)


def test_journal_reopen_preserves_editorial_history(tmp_path):
    root = tmp_path / "private"
    with journalist(root) as journal:
        fixture = Fixture(journal)
        package, access = fixture.package, fixture.access
        fixture.sign()
        revised = replace(package, revision="r2", previous=package.digest, title="A fictional alternate title")
        _accept(fixture, revised)
    with journalist(root) as journal:
        reopened = ArticleDesk(journal, OPERATORS)
        assert reopened.status(package.article, access, actor=EDITOR).stage is Stage.INVALIDATED
        correction, = reopened.corrections(package.article, actor=EDITOR)
        assert correction.outcome is Vote.ACCEPT
        assert correction.prior_digest == package.digest and correction.proposed_digest == revised.digest
        assert package.title in reopened.preview(package.article, access, actor=EDITOR, revision_digest=package.digest)


def test_packaged_schema_and_reopen_exact_unicode_draft(journal):
    fixture = Fixture(journal, Workflow.INTERVIEW)
    contracts = Path(__file__).resolve().parents[1] / "contracts"
    schema = json.loads((contracts / "article-review.schema.json").read_text())
    facts = json.loads((contracts / "fact-check.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    registry = Registry().with_resource(facts["$id"], Resource.from_contents(facts))
    validator = Draft202012Validator(schema, registry=registry)
    body = {"schema_version": 1, "package": asdict(fixture.package)}
    encoded = json_record(body).encode()
    assert validator.is_valid(json.loads(encoded))
    assert parse_package(encoded) == fixture.package
    assert ORIGINAL.encode() in encoded and RENDITION.encode() in encoded
    with pytest.raises(ValueError, match="invalid_article_package_input"):
        parse_package(encoded.replace(b'"schema_version":1', b'"schema_version":1,"schema_version":1'))


def test_synthetic_replay_proves_reviewed_correction_and_rollback():
    report = replay_corrections()
    assert report["initial"] is report["rejected"] is report["reviewed_revision"] is Stage.APPROVED
    assert report["accepted"] is report["rollback"] is Stage.INVALIDATED
    assert report["history"][-1]["kind"] is EditKind.ROLLBACK
    assert "Candidate text withheld" in report["preview_after_retraction"]


def test_unlicensed_source_copy_in_seo_metadata_is_withheld(journal):
    fixture = Fixture(journal)
    current = fixture.package
    mirrored = "The equipment list gives an input count of 12 for the designated mixer revision."
    updated = replace(current, revision="r2", previous=current.digest, seo=replace(current.seo, description=mirrored))
    _accept(fixture, updated)
    status = fixture.desk.status(current.article, fixture.access, actor=EDITOR)
    assert status.metadata_hold is HoldCode.METADATA
    assert mirrored not in fixture.desk.preview(current.article, fixture.access, actor=EDITOR)
    identity = fixture.desk.corrections(current.article, actor=EDITOR)[0].id
    diff = fixture.desk.correction_diff(current.article, identity, fixture.access, actor=EDITOR)
    assert diff[0].passage == "article/seo" and diff[0].display_withheld
