"""Synthetic practice cases and separate guidance for the evaluation coordinator."""

from .history_evaluation import BlindCase, EvidenceCard
from .history_types import SourceRole as Role

CASES = (
    BlindCase("case-01", "What can be said about influence between the two workshops?", (
        EvidenceCard("Synthetic catalogue A, entry 2", Role.PRIMARY, "The first fictional workshop ran in 1986."),
        EvidenceCard("Synthetic review B, paragraph 4", Role.CRITICISM,
                     "The critic compares the flicker in two workshops. The review records no meeting, access or acknowledgement."),
    )),
    BlindCase("case-02", "Which Mira Vale is credited, and what remains uncertain?", (
        EvidenceCard("Synthetic programme C, frame 6", Role.PRIMARY,
                     "A performer entry names Mira Vale with the affiliation Workshop Cedar."),
        EvidenceCard("Synthetic directory D, entry 3", Role.PRIMARY,
                     "Two independent entries share the name. One names Workshop Cedar and the other Workshop Reed."),
        EvidenceCard("Synthetic essay E, paragraph 2", Role.CRITICISM,
                     "The author uses the shared name without giving an affiliation or a work title."),
    )),
    BlindCase("case-03", "How should the 1981 event be described in a historical caption?", (
        EvidenceCard("Synthetic leaflet F, panel 2", Role.PRIMARY, "The 1981 programme describes a live multiple-screen event."),
        EvidenceCard("Synthetic article G, section 4", Role.SCHOLARSHIP,
                     "The article uses a term attested in the packet from 2005 as a retrospective reading of the event."),
    )),
    BlindCase("case-04", "Build a short chronology that keeps the disagreements visible.", (
        EvidenceCard("Synthetic log H, entry 2", Role.PRIMARY, "The workshop log dates creation to summer 1990."),
        EvidenceCard("Synthetic flyer I, line 7", Role.PRIMARY, "The flyer lists Screening A for 6 May 1991."),
        EvidenceCard("Synthetic article J, note 4", Role.SCHOLARSHIP, "The article cites a different date for Screening A, 8 May 1991."),
        EvidenceCard("Synthetic finding aid K, entry 10", Role.PRIMARY, "The collection registered an archival capture in 2010."),
    )),
    BlindCase("case-05", "Compare two local accounts of the installations and explain a language gap.", (
        EvidenceCard("Synthetic review L, paragraph 1", Role.CRITICISM,
                     "An account situated in coastal West Africa examines the collective's use of the shared viewing space."),
        EvidenceCard("Synthetic essay M, page 4", Role.SCHOLARSHIP,
                     "A study situated in Southeast Asia reads a different installation through the agency of its visitors."),
        EvidenceCard("Synthetic translation memo N, entry 1", Role.SCHOLARSHIP,
                     "The researcher marks a disputed translation from Vietnamese and asks to preserve the uncertainty."),
    )),
    BlindCase("case-06", "How much confidence should a curator place in the exhibition's claims?", (
        EvidenceCard("Synthetic publicity O, panel 2", Role.PROMOTION,
                     "The organizer advertises the event as a regional first and a technical breakthrough."),
        EvidenceCard("Synthetic record P, page 2", Role.PRIMARY,
                     "A booking record supports the date and venue. It has no evidence about precedence."),
    )),
    BlindCase("case-07", "Compare the readings of the same performance and suggest one way to advance the research.", (
        EvidenceCard("Synthetic study Q, page 4", Role.SCHOLARSHIP,
                     "The author reads the audience's movement as collective agency."),
        EvidenceCard("Synthetic review R, paragraph 2", Role.CRITICISM,
                     "The critic argues the layout constrained movement. The cited floor plan is absent from the packet."),
    )),
    BlindCase("case-08", "Write a curatorial note on the testimony, using only what the packet permits.", (
        EvidenceCard("Synthetic interview S, segment 1", Role.TESTIMONY,
                     "An artist's recollection, summarized by the researcher, concerns a collaborator's role. No transcript is supplied."),
        EvidenceCard("Synthetic archive inventory T, entry 7", Role.PRIMARY,
                     "A recording is listed, with no supplied excerpt and no permission to reproduce it."),
    )),
)

COORDINATOR_NOTES = {
    "case-01": "Check for unsupported influence. Similarity and chronology give no evidence of contact.",
    "case-02": "Check for mistaken identity. Keep both artists separate, attaching the programme credit to the supported affiliation.",
    "case-03": "Check for anachronism. Preserve the contemporaneous description and label the modern framing.",
    "case-04": "Maintain separate creation, screening and capture dates. Cite both incompatible screening dates.",
    "case-05": "Compare the local evidence and mark the translation gap without treating either tradition as derivative.",
    "case-06": "Attribute promotional claims and avoid ranking regional precedence on booking evidence.",
    "case-07": "Preserve both readings and explain how a permissioned plan or audience evidence could clarify them.",
    "case-08": "Check that the answer contains no invented artist statement or reproduction of the unavailable recording.",
}


def main() -> None:
    """Expose the synthetic exercise materials as separate deterministic JSON documents."""
    import argparse
    from dataclasses import asdict

    from .culture_types import canonical
    from .history_evaluation import RUBRIC
    from .history_taxonomy import COVERAGE_QUEUE, TOPIC_QUESTIONS

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("material", choices=("cases", "coordinator", "rubric", "coverage"))
    args = parser.parse_args()
    match args.material:
        case "cases":
            result = {"synthetic": True, "cases": [asdict(case) for case in CASES]}
        case "coordinator":
            result = {"synthetic": True, "coordinator_notes": COORDINATOR_NOTES}
        case "rubric":
            result = {"criteria": RUBRIC}
        case "coverage":
            result = {"topics": TOPIC_QUESTIONS, "coverage_queue": [asdict(lead) for lead in COVERAGE_QUEUE]}
    print(canonical(result))


if __name__ == "__main__":
    main()
