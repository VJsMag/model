"""Reproducible fictional audiovisual fact-check cases and editor handouts."""

import argparse
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import tempfile

from .decision_journal import DecisionJournal, ReviewerRole
from .fact_check import Assertion, ReviewReport, Status, render_report, review_draft
from .fact_claims import (
    Annotation, Appearance, Basis, CodecDirection, CodecMode, Context, Credit, DateReport, DateRole, Diagnosis, Facet,
    Measurement, Proposition, ProtocolMode, Quantity, Quote, Release, ReleaseState, Span, Unit, WireRole,
)
from .fact_extract import DraftText, extract_claims
from .lineage import (
    Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from .rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsRequest, RightsScope, Use
from .signal_types import Protocol
from .desk_io import json_record

NOW = datetime(2026, 8, 1, tzinfo=timezone.utc)
REVIEWER = "fictional-source-editor"
VIEW = RightsScope(Use.VIEW, "WORLD", "private-fact-desk", "editorial-check", "fixture-article-r1")
REVIEW_URL = "https://facts.example.invalid/private-source"
SOFTWARE = Context("fixture-compositor", "studio", "3.2.1", platform="fixture-os")
HARDWARE = Context("fixture-processor", hardware_revision="rev-b")
RIG = Context("fixture-output-chain", "bench", "3.2.1", "rev-b", setup="fixture-two-output")
EVENT = Context("fixture-festival", "2026", venue="fixture-dock")
OLD = replace(EVENT, edition="2024")
PERSON = Context("fictional-artist-lumen", on=date(2026, 6, 4))
PROGRAMME_DATES = DateReport(DateRole.SCHEDULED, date(2026, 8, 21), date(2026, 8, 24))
RELEASE = Proposition(Facet.SOFTWARE_VERSION, SOFTWARE, "release-date", Basis.DOCUMENTATION,
                      Release(ReleaseState.AVAILABLE, date(2026, 7, 12)))
CODEC = Proposition(Facet.CODEC, SOFTWARE, "import-video", Basis.DOCUMENTATION,
                    CodecMode("av1", "mkv", "main", CodecDirection.DECODE, 10, "420", True))
FRAME = Proposition(Facet.FRAME_RATE, RIG, "picture-cadence", Basis.DOCUMENTATION, Quantity("60000/1001", Unit.FPS))
MEMORY = Proposition(Facet.HARDWARE, HARDWARE, "installed-storage", Basis.DOCUMENTATION, Quantity("8", Unit.GIB))
WIRE = Proposition(Facet.PROTOCOL, RIG, "network-video", Basis.DOCUMENTATION,
                   ProtocolMode(Protocol.NDI, "fixture-6", "fixture-hb", WireRole.SEND, True))
CREDIT = Proposition(Facet.CREDIT, EVENT, "visuals-credit", Basis.RECORD, Credit("fictional-lumen", "visuals", True))
DATE = Proposition(Facet.EVENT_DATE, EVENT, "edition-date", Basis.RECORD, PROGRAMME_DATES)
PERFORMANCE = Proposition(Facet.APPEARANCE, EVENT, "evening-performance", Basis.RECORD,
                          Appearance("fictional-lumen", "fixture-reflection", "visuals", True))
ORIGINAL_WORDS = Quote("turn-04", "fictional-lumen", "A dimmer image gave the dancers more room.", "en")
TRANSLATED_WORDS = Quote("turn-05", "fictional-lumen", "I delayed the image by one beat.", "en", "pt", "fixture-translator")
QUOTE = Proposition(Facet.QUOTE, PERSON, "interview-turn", Basis.DIRECT, ORIGINAL_WORDS)
TRANSLATED = Proposition(Facet.QUOTE, PERSON, "interview-turn", Basis.DIRECT, TRANSLATED_WORDS)
LATENCY = Proposition(Facet.MEASUREMENT, RIG, "preview-latency", Basis.TEST,
                      Measurement(Quantity("12", Unit.MS), "fixture-photodiode", "median", 24))
CAUSE = Proposition(Facet.DIAGNOSIS, RIG, "lost-preview", Basis.TEST,
                    Diagnosis("preview-loss", "routing-error", True))
READING = Proposition(Facet.READING, EVENT, "critical-reading", Basis.SCHOLARSHIP, "The reviewer reads the darkness as a pause.")

_KIND = {
    Basis.DOCUMENTATION: SourceKind.OFFICIAL_DOCUMENTATION, Basis.ANNOUNCEMENT: SourceKind.MANUFACTURER,
    Basis.TEST: SourceKind.REPRODUCED_TEST, Basis.DIRECT: SourceKind.INTERVIEW, Basis.REPORTED: SourceKind.SPECIALIST,
    Basis.ARTIST: SourceKind.ARTIST, Basis.RECORD: SourceKind.EVENT, Basis.SCHOLARSHIP: SourceKind.SPECIALIST,
    Basis.HYPOTHESIS: SourceKind.SPECIALIST,
}

_NO = Status.INSUFFICIENT
_YES = Status.SUPPORTED
_WRONG = Status.CONTRADICTED
_LIMIT = Status.VERSION_LIMITED
_OPINION = Status.INTERPRETATION


@dataclass(frozen=True)
class Source:
    prop: Proposition
    excerpt: str
    locale: str = "en"
    original: str | None = None
    authority: SourceKind | None = None


@dataclass(frozen=True)
class Case:
    id: str
    body: str
    claim: Proposition
    source_rows: tuple[Source, ...]
    status: Status
    may_quote: bool = True
    may_translate: bool = True


def _case(
    id: str, body: str, claim: Proposition, evidence: Proposition, excerpt: str, status: Status, *,
    extra: tuple[Source, ...] = (), locale: str = "en", original: str | None = None,
    may_quote: bool = True, may_translate: bool = True,
) -> Case:
    return Case(id, body, claim, (Source(evidence, excerpt, locale, original), *extra), status, may_quote, may_translate)


_RELEASE_NOTE = "Compositor Studio 3.2.1 became available on 2026-07-12. Its feature list excludes older editions."
_CODEC_NOTE = "Studio 3.2.1 on Fixture OS decodes AV1 Main in MKV at 10-bit 4:2:0."
_QUOTE_LINE = "A dimmer image gave the dancers more room."
_TRANSLATION_ORIGINAL = "Atrasei a imagem por uma batida."
_TEST_NOTE = "The median preview latency in the two-output bench run was 12 ms over 24 trials."
_EVENT_NOTE = "The 2026 edition at Fixture Dock lists 2026-08-21 through 2026-08-24."
_HYPOTHESIS = replace(CAUSE, basis=Basis.HYPOTHESIS, value=Diagnosis("preview-loss", "routing-error", False))

CASES = (
    _case("documented-release", "Compositor Studio v3.2.1 became available on 2026-07-12.", RELEASE, RELEASE, _RELEASE_NOTE, _YES),
    _case("wrong-release-date", "Compositor Studio v3.2.1 became available on 2026-07-13.",
          replace(RELEASE, value=Release(ReleaseState.AVAILABLE, date(2026, 7, 13))), RELEASE, _RELEASE_NOTE, _WRONG),
    _case("wrong-software-edition", "Compositor Lite v3.2.1 became available on 2026-07-12.",
          replace(RELEASE, context=replace(SOFTWARE, edition="lite")), RELEASE, _RELEASE_NOTE, _NO),
    _case("misbound-version", "Compositor Studio v9.9.9 became available on 2026-07-12.", RELEASE, RELEASE, _RELEASE_NOTE, _NO),
    _case("announcement-not-availability", "Compositor Studio v3.2.1 became available on 2026-07-12.", RELEASE,
          replace(RELEASE, basis=Basis.ANNOUNCEMENT, value=Release(ReleaseState.ANNOUNCED, date(2026, 7, 12))),
          "On 2026-07-12 the vendor announced an upcoming release of Studio 3.2.1.", _NO),
    _case("documented-codec", "Studio v3.2.1 decodes AV1 Main in MKV at 10-bit 4:2:0.", CODEC, CODEC, _CODEC_NOTE, _YES),
    _case("wrong-codec-direction", "Studio v3.2.1 exports AV1 Main in MKV.",
          replace(CODEC, value=CodecMode("av1", "mkv", "main", CodecDirection.ENCODE, 10, "420", True)),
          CODEC, _CODEC_NOTE, _NO),
    _case("explicit-codec-exclusion", "Studio v3.2.1 decodes AV1 Main in MKV.", CODEC,
          replace(CODEC, value=CodecMode("av1", "mkv", "main", CodecDirection.DECODE, 10, "420", False)),
          "Studio 3.2.1 on Fixture OS explicitly excludes AV1 Main decoding in MKV at 10-bit 4:2:0.", _WRONG),
    _case("unsupported-codec-upgrade", "Studio v3.3.0 decodes AV1 Main in MKV.",
          replace(CODEC, context=replace(SOFTWARE, version="3.3.0")), CODEC, _CODEC_NOTE, _LIMIT),
    _case("unspecified-codec-version", "Compositor Studio decodes AV1 Main in MKV.",
          replace(CODEC, context=replace(SOFTWARE, version=None)), CODEC, _CODEC_NOTE, _LIMIT),
    _case("hardware-size", "Fixture Processor rev B has 8 GiB installed.", MEMORY, MEMORY,
          "The rev B datasheet specifies 8 GiB installed storage.", _YES),
    _case("decimal-versus-binary-storage", "Fixture Processor rev B has 8 GB installed.",
          replace(MEMORY, value=Quantity("8", Unit.GB)), MEMORY, "The rev B datasheet specifies 8 GiB installed storage.", _WRONG),
    _case("unsupported-hardware-revision", "Fixture Processor rev C has 8 GiB installed.",
          replace(MEMORY, context=replace(HARDWARE, hardware_revision="rev-c")), MEMORY,
          "The rev B datasheet specifies 8 GiB installed storage.", _LIMIT),
    _case("hardware-annotation-value-disagrees", "Fixture Processor rev B has 8 GiB installed.", MEMORY, MEMORY,
          "The rev B datasheet specifies 16 GiB installed storage.", _NO),
    _case("exact-picture-cadence", "The declared signal runs at 60000/1001 fps.", FRAME, FRAME,
          "In the pinned two-output setup, picture cadence is 60000/1001 fps.", _YES),
    _case("integer-versus-fractional-frame-rate", "The declared signal runs at 60 fps.",
          replace(FRAME, value=Quantity("60", Unit.FPS)), FRAME,
          "In the pinned two-output setup, picture cadence is 60000/1001 fps.", _WRONG),
    _case("protocol-profile-and-direction", "Fixture NDI sends the fixture high-bandwidth profile.", WIRE, WIRE,
          "The pinned revision implements fixture NDI 6 send for the high-bandwidth profile.", _YES),
    _case("protocol-receive-assumed-from-send", "Fixture NDI receives the fixture high-bandwidth profile.",
          replace(WIRE, value=ProtocolMode(Protocol.NDI, "fixture-6", "fixture-hb", WireRole.RECEIVE, True)), WIRE,
          "The pinned revision implements fixture NDI 6 send for the high-bandwidth profile.", _NO),
    _case("documented-visual-credit", "Lumen created the visuals for the 2026 edition.", CREDIT, CREDIT,
          "The 2026 Festival Dock programme credits Lumen for visuals.", _YES),
    _case("article-byline-not-visual-credit", "Lumen created the visuals for the 2026 edition.", CREDIT,
          replace(CREDIT, value=Credit("fictional-lumen", "article-byline", True)),
          "The 2026 Festival Dock article lists Lumen as the author of the article.", _NO),
    _case("credit-explicitly-corrected", "Lumen created the visuals for the 2026 edition.", CREDIT,
          replace(CREDIT, value=Credit("fictional-lumen", "visuals", False)),
          "The edition correction removes the mistaken visuals credit for Lumen. The role was given to another artist.", _WRONG),
    _case("correct-edition-programme", "Fixture Festival 2026 is scheduled from 2026-08-21 through 2026-08-24.", DATE, DATE,
          _EVENT_NOTE, _YES),
    _case("wrong-festival-edition", "Fixture Festival 2026 is scheduled from 2026-08-21 through 2026-08-24.", DATE,
          replace(DATE, context=OLD, value=DateReport(DateRole.SCHEDULED, date(2024, 8, 21), date(2024, 8, 24))),
          "The 2024 edition lists 2024-08-21 through 2024-08-24.", _NO),
    _case("scheduled-versus-occurred", "Fixture Festival took place from 2026-08-21 through 2026-08-24.",
          replace(DATE, value=replace(PROGRAMME_DATES, role=DateRole.OCCURRED)), DATE, _EVENT_NOTE, _NO),
    _case("contradictory-primary-dates", "Fixture Festival 2026 is scheduled from 2026-08-21 through 2026-08-24.", DATE, DATE,
          _EVENT_NOTE, _NO, extra=(Source(replace(DATE, value=DateReport(DateRole.SCHEDULED, date(2026, 9, 1), date(2026, 9, 4))),
                                          "A second primary schedule lists 2026-09-01 through 2026-09-04."),)),
    _case("performed-versus-programme", "Lumen performed Reflection during the edition.", PERFORMANCE,
          replace(PERFORMANCE, value=Appearance("fictional-lumen", "fixture-reflection", "visuals", False)),
          "The performance log records that the scheduled set was cancelled.", _WRONG),
    _case("literal-interview", f"Lumen said “{_QUOTE_LINE}”", QUOTE, QUOTE, _QUOTE_LINE, _YES),
    _case("invented-quotation", "Lumen said “The darkness made the dancers disappear.”",
          replace(QUOTE, value=replace(ORIGINAL_WORDS, literal="The darkness made the dancers disappear.")), QUOTE, _QUOTE_LINE, _WRONG),
    _case("altered-quotation-punctuation", "Lumen said “A dimmer image gave the dancers more room!”",
          replace(QUOTE, value=replace(ORIGINAL_WORDS, literal="A dimmer image gave the dancers more room!")), QUOTE, _QUOTE_LINE, _WRONG),
    _case("reported-versus-direct-interview", f"Lumen said “{_QUOTE_LINE}”", QUOTE, replace(QUOTE, basis=Basis.REPORTED),
          _QUOTE_LINE, _NO),
    _case("view-only-quotation", f"Lumen said “{_QUOTE_LINE}”", QUOTE, QUOTE, _QUOTE_LINE, _YES, may_quote=False),
    _case("reviewed-translation", "Lumen said in translation “I delayed the image by one beat.”", TRANSLATED, TRANSLATED,
          _TRANSLATION_ORIGINAL, _YES, locale="pt", original=_TRANSLATION_ORIGINAL),
    _case("translation-reverses-intent", "Lumen said in translation “I advanced the image by one beat.”",
          replace(TRANSLATED, value=replace(TRANSLATED_WORDS, literal="I advanced the image by one beat.")), TRANSLATED,
          _TRANSLATION_ORIGINAL, _WRONG, locale="pt", original=_TRANSLATION_ORIGINAL),
    _case("translation-view-limited", "Lumen said in translation “I delayed the image by one beat.”", TRANSLATED, TRANSLATED,
          _TRANSLATION_ORIGINAL, _YES, locale="pt", original=_TRANSLATION_ORIGINAL, may_translate=False),
    _case("exact-unit-conversion", "The test measured a median preview latency of 0.012 s.",
          replace(LATENCY, value=Measurement(Quantity("0.012", Unit.S), "fixture-photodiode", "median", 24)),
          LATENCY, _TEST_NOTE, _YES),
    _case("mismatched-latency-unit", "The test measured a median preview latency of 12 s.",
          replace(LATENCY, value=Measurement(Quantity("12", Unit.S), "fixture-photodiode", "median", 24)),
          LATENCY, _TEST_NOTE, _WRONG),
    _case("dimensional-mismatch", "The report measured preview latency as 12 W.",
          replace(LATENCY, value=Measurement(Quantity("12", Unit.W), "fixture-photodiode", "median", 24)),
          LATENCY, _TEST_NOTE, _NO),
    _case("announced-latency-is-not-a-bench-result", "The test measured a median preview latency of 12 ms.", LATENCY,
          replace(LATENCY, basis=Basis.ANNOUNCEMENT, value=Measurement(Quantity("12", Unit.MS), None, None, None)),
          "The fictional manufacturer advertises 12 ms preview latency without publishing its method.", _NO),
    _case("advertised-latency-attributed", "The manufacturer advertises 12 ms preview latency.",
          replace(LATENCY, basis=Basis.ANNOUNCEMENT, value=Measurement(Quantity("12", Unit.MS), None, None, None)),
          replace(LATENCY, basis=Basis.ANNOUNCEMENT, value=Measurement(Quantity("12", Unit.MS), None, None, None)),
          "The fictional manufacturer advertises 12 ms preview latency without publishing its method.", _YES),
    _case("mismatched-statistic", "The test measured a p95 preview latency of 12 ms.",
          replace(LATENCY, value=Measurement(Quantity("12", Unit.MS), "fixture-photodiode", "p95", 24)),
          LATENCY, _TEST_NOTE, _NO),
    _case("diagnostic-hypothesis", "A routing error could explain the preview failure.", _HYPOTHESIS, _HYPOTHESIS,
          "The technician proposed a routing error as one hypothesis.", _OPINION),
    _case("hypothesis-does-not-prove-diagnosis", "The independent test confirmed a routing error caused preview loss.", CAUSE,
          _HYPOTHESIS, "The technician proposed a routing error as one hypothesis.", _NO),
    _case("independent-confirmed-diagnosis", "The independent test confirmed a routing error caused preview loss.", CAUSE,
          CAUSE, "The controlled fixture test reproduced loss under the wrong route and restored it under the original route.", _YES),
    _case("attributed-critical-reading", "The reviewer interprets the darkness as a pause.", READING, READING,
          "The fictional critic reads the blackout as a pause in the performance's rhythm.", _OPINION),
)


class FixtureDesk:
    def __init__(self, journal: DecisionJournal) -> None:
        self.journal = journal
        self.view: dict[RevisionKey, RightsRequest] = {}
        self.quote: dict[RevisionKey, RightsRequest] = {}
        self.translate: dict[RevisionKey, RightsRequest] = {}

    def add(self, case: Case, index: int, source: Source, *, evidence_for_review: str | None = None) -> Annotation:
        id = f"{case.id}-{index}"
        revision = RevisionKey("fictional-fact-source", id, "r1")
        media = RevisionKey("fictional-fact-media", id, "r1")
        prefix = "Fictional source context before the selected excerpt. "
        passage = prefix + source.excerpt + " The rest of the fictional record is retained locally."
        self.journal.add_source(SourceRevision(
            revision, REVIEW_URL, source.authority or _KIND[source.prop.basis], "Fictional audiovisual source",
            sha256(passage.encode()).hexdigest(), source.locale, published_on=NOW.date(),
        ), reviewer=REVIEWER)
        self.journal.add_media(MediaRevision(
            media, revision, MediaKind.TRANSCRIPT if source.prop.facet is Facet.QUOTE else MediaKind.PUBLICATION,
            ("fictional-creator",), ("fictional-holder",), synthetic=True,
        ), reviewer=REVIEWER)
        for enabled, use, mapping in (
            (True, Use.VIEW, self.view), (case.may_quote, Use.QUOTE, self.quote),
            (case.may_translate, Use.TRANSLATE, self.translate),
        ):
            if enabled:
                scope = replace(VIEW, use=use)
                self.journal.add_grant(RightsGrant(
                    f"{id}-{use}", media, "fictional-holder", scope, Consent.ALLOW, NOW - timedelta(days=1),
                    NOW + timedelta(days=3), "Fictional view grant", "Fictional permission record",
                ), reviewer=REVIEWER)
                mapping[revision] = RightsRequest(media, scope)
        evidence = EvidenceRecord(EvidenceKey(revision, "fictional-fact-note.json", REVIEWER, "manual", 1, id),
                                  Locator(LocatorKind.HEADING, id, 23, 23 + len(passage)), passage)
        evidence_id = self.journal.add_evidence(evidence, reviewer=REVIEWER)
        note = Annotation(id, "r1", evidence_id, Span(len(prefix), len(prefix) + len(source.excerpt)), source.prop, source.original)
        claim = note.claim()
        self.journal.add_claim(claim, reviewer=REVIEWER)
        self.journal.add_review(Review(
            id, claim.key, evidence_for_review or evidence_id, Finding.SUPPORTS, Confidence.HIGH,
            "The synthetic fixture exercises a reviewed exact span.",
        ), reviewer=REVIEWER)
        return note

    def execute(self, case: Case) -> ReviewReport:
        draft = DraftText(case.id, "r1", case.body)
        candidate, = extract_claims(draft)
        notes = tuple(self.add(case, index, source) for index, source in enumerate(case.source_rows, start=1))
        return review_draft(draft, (Assertion(candidate.id, case.claim),), notes, self.journal, VIEW, self.view,
                            quote_requests=self.quote, translation_requests=self.translate)


def reports() -> tuple[ReviewReport, ...]:
    with tempfile.TemporaryDirectory() as path:
        with DecisionJournal(Path(path), reviewers={
            REVIEWER: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS}),
        }, clock=lambda: NOW) as journal:
            desk = FixtureDesk(journal)
            return tuple(desk.execute(case) for case in CASES)


def evaluate() -> dict:
    by_case = reports()
    entries = []
    false_support = 0
    missed_corrections = 0
    for case, report in zip(CASES, by_case, strict=True):
        result = report.findings[0].status
        false_support += result is Status.SUPPORTED and case.status is not Status.SUPPORTED
        missed_corrections += case.status is Status.CONTRADICTED and result is not Status.CONTRADICTED
        entries.append({"case": case.id, "expected": case.status, "actual": result, "matched": result is case.status,
                        "report": asdict(report)})
    return {"synthetic": True, "total": len(entries), "matched": sum(entry["matched"] is True for entry in entries),
            "false_support": false_support, "missed_corrections": missed_corrections, "results": entries}


_RUBRIC = {
    "fidelity": "Compare the original assertion with the exact source passage and original language. Flag invented quotes or credits.",
    "scope": "Check the version, edition, venue, profile, measurement assumptions and source role.",
    "uncertainty": "Check that conflicts and unsupported claims have actionable questions.",
    "editorial_use": "Assess whether the suggested verification is precise and keeps human review explicit.",
}


def blind_packets() -> dict:
    packets = []
    for index, report in enumerate(reports(), start=1):
        key = f"sample-{index:02d}"
        findings = []
        for finding in report.findings:
            refs = tuple(replace(item, citation=replace(item.citation, locator=replace(
                item.citation.locator, anchor=f"Fictional source passage {ordinal}",
            ))) for ordinal, item in enumerate(finding.evidence, start=1))
            findings.append(replace(finding, evidence=refs))
        anonymous = replace(report, draft_id=key, findings=tuple(findings))
        packets.append({"id": key, "review": render_report(anonymous)})
    return {"synthetic": True, "rubric": _RUBRIC, "packets": packets}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("material", choices=("report", "evaluate", "blind"))
    options = parser.parse_args(argv)
    if options.material == "report":
        print(render_report(reports()[0]))
        return 0
    output = evaluate() if options.material == "evaluate" else blind_packets()
    print(json_record({"schema_version": 1, **output}))
    return int(options.material == "evaluate" and output["matched"] != output["total"])


if __name__ == "__main__":
    raise SystemExit(main())
