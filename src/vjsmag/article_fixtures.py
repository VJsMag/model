"""Reproducible fictional article workflows and correction replay."""

import argparse
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import tempfile

from .article_gate import ReviewAccess
from .article_review import ArticleDesk
from .article_types import (
    LANE_ROLE, RECIPES, DraftPackage, ImageRequirement, OpenDecision, Operator, OutlineEntry, Passage, PassageKind,
    Pitch, ProtectedTerm, Role, SeoSuggestion, Stage, TextClaim, TranslationNote, Vote, Workflow, required_lanes,
)
from .decision_journal import DecisionJournal, ReviewerRole
from .desk_io import json_record
from .fact_claims import (
    Annotation, Appearance, Basis, Context, Credit, DateReport, DateRole, Facet, Measurement, Proposition, Quantity, Quote,
    Span, Unit,
)
from .lineage import Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision
from .rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsRequest, RightsScope, Use

NOW = datetime(2026, 8, 24, tzinfo=timezone.utc)
EDITOR = "fixture-editor"
AUTHOR = "fixture-author"
FACT = "fixture-fact"
RIGHTS = "fixture-rights"
COPY = "fixture-copy"
RESEARCH = "fixture-research"
TECH = "fixture-tech"
CRITIC = "fixture-critic"
INTERVIEWER = "fixture-interviewer"
TRANSLATION = "fixture-translation"
OPERATORS = {
    EDITOR: Operator(frozenset({Role.EDITOR})),
    AUTHOR: Operator(frozenset({Role.AUTHOR}), "Inês Fixture"),
    FACT: Operator(frozenset({Role.FACT_CHECKER})),
    RIGHTS: Operator(frozenset({Role.RIGHTS_REVIEWER})),
    COPY: Operator(frozenset({Role.COPY_EDITOR})),
    RESEARCH: Operator(frozenset({Role.RESEARCHER})),
    TECH: Operator(frozenset({Role.TECHNICAL_REVIEWER})),
    CRITIC: Operator(frozenset({Role.CRITIC})),
    INTERVIEWER: Operator(frozenset({Role.INTERVIEWER})),
    TRANSLATION: Operator(frozenset({Role.TRANSLATION_REVIEWER})),
}
ACTOR_FOR = {role: actor for actor, operator in OPERATORS.items() for role in operator.roles}
ARTIST_NAMES = {"fixture-maria": "María Rocha", "fixture-julia": "Júlia Dávila", "fixture-image-maker": "João Fixture"}
EVENT = Context("fixture-festival", "2026", venue="fixture-dock")
SETUP = Context("fixture-mixer", "studio", "3.2.1", "rev-a", setup="fixture-bench")
IMAGE_ALT = "A fictional two-deck console against a black rehearsal backdrop."
ORIGINAL = "Júlia Dávila deixou a textura em suspensão."
RENDITION = "Júlia Dávila left the texture suspended."
QUOTE_VALUE = Quote("fixture-turn-4", "fixture-maria", RENDITION, "en", "pt", TRANSLATION)
TRANSLATION_NOTE = TranslationNote("pt", "en", TRANSLATION, "The fixture rendition retains the original named collaborator.",
                                   (ProtectedTerm("Júlia Dávila", "Júlia Dávila"),))


@dataclass(frozen=True)
class Material:
    candidate: str
    prop: Proposition
    excerpt: str
    authority: SourceKind
    locale: str = "en"
    original_quote: str | None = None
    kind: PassageKind = PassageKind.PROSE


HARDWARE = Material("The fixture mixer has 12 input ports.",
                    Proposition(Facet.HARDWARE, SETUP, "input-count", Basis.DOCUMENTATION, Quantity("12", Unit.COUNT)),
                    "The equipment list gives an input count of 12 for the designated mixer revision.",
                    SourceKind.OFFICIAL_DOCUMENTATION)
FRAME = Material("The fixture output runs at 60000/1001 fps.",
                 Proposition(Facet.FRAME_RATE, SETUP, "picture-cadence", Basis.DOCUMENTATION, Quantity("60000/1001", Unit.FPS)),
                 "The documented bench output mode specifies 60000/1001 fps picture cadence.", SourceKind.OFFICIAL_DOCUMENTATION)
MEASURED = Material("The median preview delay was 12 ms for the fixture setup.",
                    Proposition(Facet.MEASUREMENT, SETUP, "preview-latency", Basis.TEST,
                                Measurement(Quantity("12", Unit.MS), "fixture-clock", "median", 24)),
                    "A bench observer logged a 12 ms median delay across 24 matched timing runs.", SourceKind.REPRODUCED_TEST)
CREDIT = Material("Júlia Dávila contributed live visuals for the fictional programme.",
                  Proposition(Facet.CREDIT, EVENT, "visual-credit", Basis.RECORD, Credit("fixture-julia", "visuals", True)),
                  "The event register credits Júlia Dávila for live image composition.", SourceKind.EVENT)
APPEARANCE = Material("Júlia Dávila performed the fictional Estuary set at Fixture Dock.",
                      Proposition(Facet.APPEARANCE, EVENT, "estuary-set", Basis.RECORD,
                                  Appearance("fixture-julia", "fixture-estuary", "visuals", True)),
                      "The stage log records the completed Estuary performance with Júlia Dávila on visuals.", SourceKind.EVENT)
FESTIVAL_DATES = Material("The edition was scheduled from 2026-08-21 through 2026-08-23.",
                          Proposition(Facet.EVENT_DATE, EVENT, "scheduled-edition", Basis.RECORD,
                                      DateReport(DateRole.SCHEDULED, date(2026, 8, 21), date(2026, 8, 23))),
                          "The advance programme lists 2026-08-21 through 2026-08-23 at Fixture Dock.", SourceKind.EVENT)
INTERVIEW_QUOTE = Material(f"“{RENDITION}”",
                           Proposition(Facet.QUOTE, Context("fixture-maria", on=date(2026, 6, 4)), "turn", Basis.DIRECT, QUOTE_VALUE),
                           ORIGINAL, SourceKind.INTERVIEW, "pt", ORIGINAL, PassageKind.QUOTE)
READING = Material("The critic reads the blackout as an invitation to refocus.",
                   Proposition(Facet.READING, EVENT, "blackout-reading", Basis.SCHOLARSHIP, "The blackout redirects attention."),
                   "The review interprets the blackout as a moment for the audience to direct its attention afresh.",
                   SourceKind.SPECIALIST)
ALTERNATIVE = Material("A second fictional review interprets the same gap as interruption.",
                       Proposition(Facet.READING, EVENT, "contrasting-reading", Basis.SCHOLARSHIP, "The gap reads as an interruption."),
                       "The second critic reads the intervening dark interval as an interruption in the visual argument.",
                       SourceKind.SPECIALIST)
CAPTION = Material("Console image by João Fixture.",
                   Proposition(Facet.CREDIT, Context("fixture-console-image", "r1"), "photo-credit", Basis.RECORD,
                               Credit("fixture-image-maker", "image-credit", True)),
                   "The fictional image register identifies João Fixture as the photographer of the console.", SourceKind.EVENT,
                   kind=PassageKind.CAPTION)
ADVERTISED = Material("The vendor advertises 8 ms preview delay for the fixture configuration.",
                      Proposition(Facet.MEASUREMENT, SETUP, "advertised-delay", Basis.ANNOUNCEMENT,
                                  Measurement(Quantity("8", Unit.MS), None, None, None)),
                      "The fixture vendor quotes 8 ms as a promotional preview delay without a released protocol.",
                      SourceKind.MANUFACTURER)
MATERIALS = {
    Workflow.GUIDE: (HARDWARE, FRAME, MEASURED),
    Workflow.PROFILE: (CREDIT, APPEARANCE, CAPTION),
    Workflow.INTERVIEW: (CREDIT, INTERVIEW_QUOTE, APPEARANCE),
    Workflow.FESTIVAL: (FESTIVAL_DATES, APPEARANCE, READING),
    Workflow.CRITICISM: (APPEARANCE, READING, ALTERNATIVE),
    Workflow.PRODUCT: (HARDWARE, MEASURED, ADVERTISED),
}


class Fixture:
    def __init__(self, journal: DecisionJournal, workflow: Workflow = Workflow.GUIDE, *, quote: bool = True,
                 translate: bool = True, image: bool = True, decision: bool = False) -> None:
        self.journal = journal
        self.desk = ArticleDesk(journal, OPERATORS)
        article = f"fixture-{workflow.value.replace('_', '-')}"
        self.scope = RightsScope(Use.VIEW, "WORLD", "private-article-review", "fictional-review", article)
        self.views: dict[RevisionKey, RightsRequest] = {}
        self.quotes: dict[RevisionKey, RightsRequest] = {}
        self.translations: dict[RevisionKey, RightsRequest] = {}
        self.images: dict[RevisionKey, RightsRequest] = {}
        self.source_keys: list[RevisionKey] = []
        passages, annotations = [], []
        for index, material in enumerate(MATERIALS[workflow], start=1):
            passage, annotation = self._material(index, material, quote, translate, image)
            passages.append(passage)
            annotations.append(annotation)
        sections = RECIPES[workflow].sections
        title = f"Fictional {workflow.value.replace('_', ' ')}"
        self.package = DraftPackage(
            article, "r1", workflow, title, "en", tuple(
                OutlineEntry(section, section.value.replace("_", " ").capitalize(), "Check the specific reviewed evidence.", (passage.id,))
                for section, passage in zip(sections, passages, strict=True)
            ), tuple(passages), tuple(annotations), SeoSuggestion(title, "Fictional editorial demonstration for private review.",
                                                                 ("offline editing",)),
            ("The loan and bench conditions are disclosed for this fictional desk exercise.",) if workflow is Workflow.PRODUCT else (),
            (OpenDecision("confirm-angle", "Does the narrow angle serve the intended reader?"),) if decision else (),
        )
        self.access = ReviewAccess(self.scope, self.views, self.quotes, self.translations, self.images, ARTIST_NAMES)
        self.desk.open_pitch(Pitch(article, workflow, title, "Fictional workflow and editor signoff demonstration."), actor=AUTHOR)
        self.desk.begin_research(article, "Review the permitted fixture dossier.", actor=RESEARCH)
        self.desk.submit_draft(self.package, actor=AUTHOR)

    def _material(
        self, index: int, material: Material, quote: bool, translate: bool, image: bool,
    ) -> tuple[Passage, Annotation]:
        key = f"{self.scope.article_ref}-{index}"
        revision = RevisionKey("fixture-article-source", key, "r1")
        media = RevisionKey("fixture-article-media", key, "r1")
        self.source_keys.append(revision)
        prefix = "A fictional local record for the editorial exercise. "
        passage = prefix + material.excerpt + " The accompanying source includes scope and methodology."
        is_image = material.kind is PassageKind.CAPTION
        self.journal.add_source(SourceRevision(
            revision, "https://articles.example.invalid/fixture", material.authority, "Fictional article source",
            sha256(passage.encode()).hexdigest(), material.locale, published_on=NOW.date(),
        ), reviewer=EDITOR)
        self.journal.add_media(MediaRevision(
            media, revision, MediaKind.ARTWORK if is_image else MediaKind.PUBLICATION, ("fictional-creator",), ("fictional-holder",),
            alternative_description=IMAGE_ALT if is_image else None, synthetic=True,
        ), reviewer=EDITOR)
        for enabled, use, mapping, map_key in (
            (True, Use.VIEW, self.views, revision), (quote, Use.QUOTE, self.quotes, revision),
            (translate, Use.TRANSLATE, self.translations, revision), (image and is_image, Use.REPRODUCE, self.images, media),
        ):
            if enabled:
                scope = replace(self.scope, use=use)
                self.journal.add_grant(RightsGrant(
                    f"{key}-{use}", media, "fictional-holder", scope, Consent.ALLOW, NOW - timedelta(days=1), NOW + timedelta(days=30),
                    "Fictional editorial review permission", "Fictional signed permission",
                ), reviewer=EDITOR)
                mapping[map_key] = RightsRequest(media, scope, disclose_synthetic_origin=is_image)
        item = EvidenceRecord(EvidenceKey(revision, "fixture-notes.json", EDITOR, "manual", 1, key),
                              Locator(LocatorKind.HEADING, key, 0, len(passage)), passage)
        evidence_id = self.journal.add_evidence(item, reviewer=EDITOR)
        annotation = Annotation(
            key, "r1", evidence_id, Span(len(prefix), len(prefix) + len(material.excerpt)), material.prop, material.original_quote,
        )
        claim = annotation.claim()
        self.journal.add_claim(claim, reviewer=EDITOR)
        self.journal.add_review(Review(
            key, claim.key, evidence_id, Finding.SUPPORTS, Confidence.HIGH, "Fictional reviewer checked the source annotation.",
        ), reviewer=EDITOR)
        return Passage(
            f"passage-{index}", material.kind, material.candidate, (annotation.id,),
            (TextClaim(Span(0, len(material.candidate)), material.prop),),
            TRANSLATION_NOTE if material.original_quote else None,
            ImageRequirement(media, revision, ARTIST_NAMES["fixture-image-maker"], IMAGE_ALT,
                             "Verify caption and access description in the private preview.") if is_image else None,
        ), annotation

    def sign(self, package: DraftPackage | None = None) -> Stage:
        row = package or self.package
        desk = self.desk
        desk.begin_review(row.article, row.digest, actor=AUTHOR)
        desk.confirm_byline(row.article, row.digest, actor=AUTHOR)
        for choice in row.unresolved:
            desk.resolve_decision(row.article, row.digest, choice.id, "Fictional editor confirmed the angle.", actor=EDITOR)
        for passage in row.passages:
            for lane in required_lanes(passage):
                role = RECIPES[row.workflow].specialist if lane not in LANE_ROLE else LANE_ROLE[lane]
                desk.record_review(
                    row.article, row.digest, passage.id, lane, Vote.ACCEPT, "Fictional review performed on the exact passage.",
                    self.access, review_id=f"{row.revision}-{passage.id}-{lane}", actor=ACTOR_FOR[role],
                )
        return desk.approve(row.article, row.digest, self.access, approval_id=f"approval-{row.revision}", actor=EDITOR).stage


def journalist(path: Path) -> DecisionJournal:
    return DecisionJournal(path, reviewers={EDITOR: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS})}, clock=lambda: NOW)


def workflows() -> dict:
    run = []
    with tempfile.TemporaryDirectory() as path:
        for index, kind in enumerate(Workflow, start=1):
            with journalist(Path(path) / f"workflow-{index}") as journal:
                fixture = Fixture(journal, kind)
                stage = fixture.sign()
                preview = fixture.desk.preview(fixture.package.article, fixture.access, actor=EDITOR)
                run.append({"workflow": kind, "stage": stage, "preview": preview})
    return {"synthetic": True, "workflows": run}


def replay_corrections() -> dict:
    with tempfile.TemporaryDirectory() as path:
        with journalist(Path(path)) as journal:
            fixture = Fixture(journal)
            desk, original, access = fixture.desk, fixture.package, fixture.access
            article = original.article
            initial = fixture.sign()
            before = original.passages[0]
            text_after = "The fixture mixer provides 12 documented input ports."
            after = replace(before, candidate=text_after, claims=(replace(before.claims[0], span=Span(0, len(text_after))),))
            proposed = replace(original, revision="r2", previous=original.digest, passages=(after, *original.passages[1:]))
            desk.propose_correction(proposed, edit_id="wording-rejected", reason="A fictional alternate phrasing.", actor=AUTHOR)
            desk.decide_correction(article, "wording-rejected", Vote.REJECT, "Preserve the clearer original.", actor=EDITOR)
            after_rejection = desk.status(article, access, actor=EDITOR).stage
            desk.propose_correction(proposed, edit_id="wording-accepted", reason="Clarify the scope of the product claim.", actor=AUTHOR)
            delta = desk.correction_diff(article, "wording-accepted", access, actor=EDITOR)
            desk.decide_correction(article, "wording-accepted", Vote.ACCEPT, "The alternate wording suits the revised outline.", actor=EDITOR)
            after_acceptance = desk.status(article, access, actor=EDITOR).stage
            revised = fixture.sign(proposed)
            rollback = desk.propose_rollback(article, original.digest, "r3", edit_id="wording-restored",
                                             reason="Recover the original concise wording.", actor=EDITOR)
            desk.decide_correction(article, rollback.id, Vote.ACCEPT, "Original wording returns as a new draft.", actor=EDITOR)
            after_rollback = desk.status(article, access, actor=EDITOR).stage
            journal.withdraw_source(fixture.source_keys[0], reviewer=EDITOR, reason="Fictional retraction.")
            retracted_preview = desk.preview(article, access, actor=EDITOR)
            return {
                "synthetic": True, "initial": initial, "rejected": after_rejection, "accepted": after_acceptance,
                "reviewed_revision": revised, "rollback": after_rollback, "diff": [asdict(item) for item in delta],
                "history": [asdict(item) for item in desk.corrections(article, actor=EDITOR)],
                "preview_after_retraction": retracted_preview,
            }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("material", choices=("workflows", "corrections"))
    args = parser.parse_args(argv)
    result = workflows() if args.material == "workflows" else replay_corrections()
    print(json_record({"schema_version": 1, **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
