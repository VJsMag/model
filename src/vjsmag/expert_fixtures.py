"""Synthetic reviewed packets for measuring application-level expert routing."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

from .decision_journal import DecisionJournal, EvidenceBinding, ReviewerRole
from .expert_router import DEFAULT_SPECIALISTS, Entry, JournalSource
from .expert_routing import Domain
from .lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord, Finding,
    Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from .rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsScope, Use

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
ROSTER = {"fixture-reviewer": frozenset(ReviewerRole)}

# Every statement describes a fictional fixture. Similar terms intentionally recur across domains.
DATA = {
    Domain.VJ: (
        ("cue", "cue handoff visual deck standby", "The fictional visual deck keeps its standby cue on a separate layer."),
        ("grid", "beat grid rehearsal cue tempo", "The rehearsal advances one scene on every fourth beat."),
        ("layer", "clip layer resolume opacity", "Fixture clip layer transparency is checked before fade-in."),
        ("deck", "visual deck vdmx feedback", "A locked foreground deck preserves the blackout cue."),
    ),
    Domain.AV: (
        ("sync", "genlock reference lock clock", "This signal fixture reports loss of its timing reference."),
        ("ndi", "ndi feed signal path receiver", "The simulated receiver loses only the guest stream."),
        ("rate", "hdmi refresh rate display", "The test sink requests a fixed refresh from the source."),
        ("audio", "audio routing ptp signal path", "The rehearsal node logs network timing separately from audio level."),
    ),
    Domain.PROJECTION: (
        ("throw", "throw ratio projection mapping width", "The fixture assumes a centered lens and flat fronto-parallel wall."),
        ("warp", "homography control points plane", "The geometry example reserves one mapped point for verification."),
        ("overlap", "projector overlap warp blend seam", "The overlapping synthetic images are masked in projector coordinates."),
        ("shift", "lens shift pixel density projector", "The plan treats horizontal and vertical offsets separately."),
    ),
    Domain.FILM: (
        ("exposure", "shutter angle cinematography exposure", "The fictional exposure notes pair the shutter with the selected frame rate."),
        ("proxy", "proxy edit conform timeline", "The tagged editorial proxy preserves the source reel identifier."),
        ("images", "image sequence cinema delivery frames", "The fixture delivery counts only frames after its slate."),
        ("continuity", "shot composition continuity edit cut", "The storyboard marks a deliberate continuity change."),
    ),
    Domain.CODE: (
        ("fragment", "fragment shader glsl shader colour", "The fragment fixture samples normalized viewport coordinates."),
        ("feedback", "feedback buffer webgpu shader", "The fixture reads the previous render target and writes a separate target."),
        ("particles", "particle system creative coding step", "The synthetic integration step uses elapsed seconds."),
        ("wgsl", "wgsl shader compute dispatch", "The fixture tests a workgroup index against the buffer length."),
    ),
    Domain.HISTORY: (
        ("music", "visual music historical movement archive", "The fictional exhibition records one screening and a later reconstruction."),
        ("credit", "artist credit archive attribution artist", "The synthetic programme credits its installation to a collective."),
        ("cinema", "expanded cinema festival history venue", "The archive dates the venue change separately from the original edition."),
        ("video", "video art archival chronology dates", "The curatorial note marks an archival date as provisional."),
    ),
    Domain.JOURNALISM: (
        ("brief", "editorial brief story pitch reporting", "The proposed article identifies an unresolved primary-source question."),
        ("quote", "quotation fact check transcript", "The fictional transcript labels a shortened paraphrase separately."),
        ("interview", "interview questions editorial source reporting", "The interview plan asks the producer to clarify the source of the credit."),
        ("correction", "correction notice copy edit fact check", "The editorial correction preserves both the old and revised dates."),
    ),
}


@dataclass(frozen=True)
class Case:
    query: str
    expected_domains: tuple[Domain, ...]
    subjects: frozenset[str]
    version: str | None = None
    abstention: str | None = None
    paraphrase: bool = False


def _seed(
    journal: DecisionJournal, domain: Domain, subject: str, aliases: str, statement: str,
    sequence: int, *, permitted: bool = True,
) -> Entry:
    actor = "fixture-reviewer"
    def key(name: str) -> RevisionKey:
        return RevisionKey("expert-fixture", f"{name}-{sequence}", "1")

    source = key("source")
    editorial = domain in {Domain.HISTORY, Domain.JOURNALISM}
    journal.add_source(SourceRevision(source, f"urn:synthetic:expert:{sequence}",
                                     SourceKind.EVENT if editorial else SourceKind.OFFICIAL_DOCUMENTATION,
                                     "Synthetic review", sha256(statement.encode()).hexdigest(), "en", product_version="2.1"),
                       reviewer=actor)
    claim = key("claim")
    journal.add_claim(ClaimRevision(claim, statement, ClaimKind.FACT,
                                   ClaimScope.HISTORY if editorial else ClaimScope.TECHNICAL, "2.1"), reviewer=actor)
    evidence = journal.add_evidence(EvidenceRecord(
        EvidenceKey(source, "fixture", "operator", "test", 1, f"record-{sequence}"),
        Locator(LocatorKind.HEADING, "Synthetic fixture / reviewed statement", 0, len(statement)),
        statement,
    ), reviewer=actor)
    journal.add_review(Review(f"review-{sequence}", claim, evidence, Finding.SUPPORTS, Confidence.HIGH, "Synthetic review"),
                       reviewer=actor)
    component = key("component")
    journal.add_media(MediaRevision(component, source, MediaKind.PUBLICATION, (), ("fixture-holder",)), reviewer=actor)
    if permitted:
        for use in (Use.INDEX, Use.VIEW):
            journal.add_grant(RightsGrant(f"{sequence}-{use}", component, "fixture-holder", scope(use), Consent.ALLOW,
                                         NOW, NOW + timedelta(days=1), "Synthetic terms", "urn:fixture:rights"), reviewer=actor)
    binding = journal.bind_evidence(EvidenceBinding(claim, evidence, component), reviewer=actor)
    return Entry(binding, domain, subject, tuple(aliases.split()), next(spec.intents for spec in DEFAULT_SPECIALISTS if spec.domain is domain))


def scope(use: Use) -> RightsScope:
    return RightsScope(use, "CA", "local-workstation", "expert-fixture")


def seed(journal: DecisionJournal) -> tuple[Entry, ...]:
    entries: list[Entry] = []
    for domain, records in DATA.items():
        for subject, aliases, statement in records:
            entries.append(_seed(journal, domain, subject, aliases, statement, len(entries) + 1))
    entries.append(_seed(journal, Domain.VJ, "shared-handoff", "bridgehandoff cue handoff",
                         "The fixture assigns cut control to the receiver.", 101))
    entries.append(_seed(journal, Domain.AV, "shared-handoff", "bridgehandoff signal path",
                         "The fixture assigns cut control to the sender.", 102))
    entries.append(_seed(journal, Domain.HISTORY, "restricted-history", "vaultonly archival chronology",
                         "An internal review recorded a closed date.", 103, permitted=False))
    return tuple(entries)


def open_fixture(path: Path) -> DecisionJournal:
    return DecisionJournal(path, reviewers=ROSTER, clock=lambda: NOW)


def evidence(journal: DecisionJournal) -> JournalSource:
    return JournalSource(journal, scope(Use.INDEX), scope(Use.VIEW))


SINGLES = {
    Domain.VJ: (("Plan a cue handoff on the visual deck using standby.", "cue"),
                ("Verify the beat grid tempo.", "grid"), ("Which clip layer opacity does Resolume use?", "layer"),
                ("Explain the VDMX visual deck feedback.", "deck"), ("Check rehearsal cue and beat grid.", "grid"),
                ("Diagnose the clip layer opacity in Resolume.", "layer")),
    Domain.AV: (("Diagnose genlock reference loss.", "sync"), ("Check the NDI feed receiver.", "ndi"),
                ("Verify HDMI refresh rate.", "rate"), ("Investigate the PTP audio routing.", "audio"),
                ("Confirm signal path and NDI feed availability.", "ndi"), ("Explain the HDMI display refresh rate.", "rate")),
    Domain.PROJECTION: (("Estimate the projection mapping width using the throw ratio.", "throw"),
                        ("Check homography control points.", "warp"), ("Explain projector overlap warp blend.", "overlap"),
                        ("Verify lens shift and pixel density.", "shift"), ("Calculate the throw ratio width.", "throw"),
                        ("Prepare the warp blend projector overlap seam.", "overlap")),
    Domain.FILM: (("Confirm the shutter angle for cinematography exposure.", "exposure"),
                  ("Check proxy edit conform.", "proxy"), ("Plan the image sequence cinema delivery.", "images"),
                  ("Explain the shot composition continuity edit.", "continuity"),
                  ("Verify the conform timeline and proxy edit.", "proxy"), ("Explain image sequence delivery frames.", "images")),
    Domain.CODE: (("Debug the GLSL fragment shader colour.", "fragment"), ("Explain the WebGPU feedback buffer.", "feedback"),
                  ("Plan the creative coding particle system.", "particles"), ("Verify the WGSL shader compute dispatch.", "wgsl"),
                  ("Check fragment shader viewport colour in GLSL.", "fragment"), ("How does the feedback buffer shader work in WebGPU?", "feedback")),
    Domain.HISTORY: (("Check visual music and the historical movement archive.", "music"),
                     ("Verify the artist credit archive attribution.", "credit"), ("Explain expanded cinema festival history and venue.", "cinema"),
                     ("Check the video art archival chronology dates.", "video"), ("What is the visual music historical movement?", "music"),
                     ("Corroborate the festival history venue in expanded cinema.", "cinema")),
    Domain.JOURNALISM: (("Draft an editorial brief for a story pitch.", "brief"), ("Check the quotation transcript.", "quote"),
                        ("Prepare interview questions about the editorial source.", "interview"),
                        ("Verify a correction notice for a copy edit.", "correction"),
                        ("Outline the story pitch and reporting editorial brief.", "brief"),
                        ("Confirm the quotation from the transcript and fact check.", "quote")),
}


def cases() -> tuple[Case, ...]:
    single = tuple(Case(query, (domain,), frozenset({subject})) for domain, fixtures in SINGLES.items()
                   for query, subject in fixtures)
    domains = tuple(Domain)
    cross = []
    for offset in (1, 3):
        for index, first in enumerate(domains):
            other = domains[(index + offset) % len(domains)]
            question, label = SINGLES[first][offset]
            second, answer = SINGLES[other][(index + offset) % 6]
            separator = " and then " if offset == 1 else "; "
            cross.append(Case(question.rstrip(".?!") + separator + second, (first, other), frozenset({label, answer})))
    adversarial = (
        Case("Tell me about gardening.", (), frozenset(), abstention="unqualified_or_ambiguous"),
        Case("Compare expanded cinema and genlock", (Domain.HISTORY, Domain.AV), frozenset(),
             version="8.0", abstention="insufficient_evidence"),
        Case("Explain bridgehandoff cue handoff.", (Domain.VJ,), frozenset(), abstention="expert_disagreement"),
        Case("Verify vaultonly archival chronology.", (Domain.HISTORY,), frozenset(), abstention="insufficient_evidence"),
        Case("Estimate the exact artist credit.", (Domain.HISTORY,), frozenset(), abstention="specialist_unqualified"),
        Case("Summarize visual music projection mapping.", (), frozenset(), abstention="unqualified_or_ambiguous"),
        Case("Check the genlock reference.", (Domain.AV,), frozenset({"sync"}), version="2.1"),
        Case("Check the genlock reference.", (Domain.AV,), frozenset(), version="3.0", abstention="insufficient_evidence"),
    )
    # These probes use less explicit terminology than the main synthetic suite.
    paraphrases = (
        Case("Which emergency visual remains in reserve during a performer change?", (Domain.VJ,), frozenset({"cue"}), paraphrase=True),
        Case("What does the tri-level reference monitor show when its lock falls away?", (Domain.AV,), frozenset({"sync"}), paraphrase=True),
        Case("How wide is the image when the lens stays fixed at the planned distance?", (Domain.PROJECTION,),
             frozenset({"throw"}), paraphrase=True),
        Case("How does the lightweight editorial copy identify its originating reel?", (Domain.FILM,), frozenset({"proxy"}), paraphrase=True),
        Case("Why alternate two render targets so each pass can read its prior result?", (Domain.CODE,),
             frozenset({"feedback"}), paraphrase=True),
        Case("Which collective made the installation according to the original programme?", (Domain.HISTORY,),
             frozenset({"credit"}), paraphrase=True),
        Case("Can we turn the unresolved premise into a commission for a feature?", (Domain.JOURNALISM,),
             frozenset({"brief"}), paraphrase=True),
        Case("Explain projector overlap warp blend; distinguish the copied remark from the transcript quotation.",
             (Domain.PROJECTION, Domain.JOURNALISM), frozenset({"overlap", "quote"}), paraphrase=True),
    )
    return (*single, *cross, *adversarial, *paraphrases)
