"""Reproduce the hierarchical versus fixed-window comparison on synthetic documents."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
import statistics
import time

from .decision_journal import Citation, WorkstationEvidence
from .evidence import stable_id
from .lineage import ClaimKind, RevisionKey, SourceKind
from .long_context import Facet, Reference, Request, Strategy, assemble
from .long_documents import Page, segment


@dataclass(frozen=True)
class Case:
    name: str
    facets: tuple[Facet, ...]
    expected: tuple[str, ...] = ()
    required: tuple[str, ...] = ()
    status: str = "review_context"
    facet_status: str | None = None
    budget: int = 5500


def _document(name: str, kind: SourceKind, source: str, passages: tuple[tuple[str, str, str | None], ...],
              *, version: str | None = None) -> tuple[WorkstationEvidence, ...]:
    key = RevisionKey("long-context-fixtures", name, "synthetic-r1")
    digest = sha256(source.encode()).hexdigest()
    blocks = segment((Page(1, source),), markdown=True)
    return tuple(
        WorkstationEvidence(stable_id("fixture-binding", label), RevisionKey("fixture-claim", label, "r1"),
                            version, statement, block.passage,
                            Citation(stable_id("fixture-evidence", label), key, f"urn:synthetic:{name}", digest,
                                     block.locator, kind), limitations,
                            ClaimKind.ARTIST_STATEMENT if kind is SourceKind.INTERVIEW else ClaimKind.FACT, version)
        for block, (label, statement, limitations) in zip(blocks, passages, strict=True)
    )


def fixtures() -> tuple[tuple[WorkstationEvidence, ...], tuple[Reference, ...], tuple[Case, ...]]:
    docs: list[WorkstationEvidence] = []

    def add(name: str, kind: SourceKind, title: str, label: str, passage: str, *,
            statement: str | None = None, limitations: str | None = None, version: str | None = None) -> None:
        docs.extend(_document(name, kind, f"# {title}\n\n{passage}\n", ((label, statement or passage, limitations),),
                              version=version))

    manual = (
        "# RIVET-08 Clock Input\n\n"
        + "The synthetic front panel uses the first indicator to identify the relevant channel group. " * 12
        + "\n\nUse 59.94 Hz with firmware 3.1 only. See Table 3.\n"
        + "\n## Lock Status\n\nThe blue indicator denotes external-clock acquisition.\n"
    )
    docs.extend(_document(
        "rivet-manual", SourceKind.OFFICIAL_DOCUMENTATION, manual,
        (("rivet-overview", "The first indicator identifies the channel group.", None),
         ("rivet", "Use 59.94 Hz with firmware 3.1 only.", None),
         ("rivet-lock", "Blue denotes external-clock acquisition.", None)), version="3.1",
    ))
    add("rivet-equipment", SourceKind.MANUFACTURER, "RIVET-08 Ratings",
        "ratings", "| Mode | Rate | Condition |\n| --- | --- | --- |\n| Reference | 59.94 Hz | External oscillator |",
        version="3.1")
    add("rivet-manual-old", SourceKind.OFFICIAL_DOCUMENTATION, "RIVET-08 Clock Input",
        "rivet-old", "Use 60 Hz with firmware 2.8 only.", version="2.8")
    add("quad-whitepaper", SourceKind.ACADEMIC, "Quádra Reflectance Trial",
        "paper", "The hypothetical trial used a matte canvas. The inference applies only below 120 lux.",
        limitations="Single sample. No curved-surface validation.")
    add("field-prog", SourceKind.EVENT, "Lúmen Circuit 2028 programme",
        "event", "Sofía Teal performed on 9 May. The East Hall listing was preliminary.")
    interview = (
        "# Léonie Márquez · Entretien\n\n"
        + "L’entretien fictif décrit les conditions de travail et les archives au début de la conversation. " * 10
        + "\n\n« La boucle était prévue pour l’essai, pas pour la projection publique. »\n"
    )
    docs.extend(_document(
        "field-interview", SourceKind.INTERVIEW, interview,
        (("fr-intro", "The discussion begins with the working conditions and archives.", None),
         ("fr", "« La boucle était prévue pour l’essai, pas pour la projection publique. »", None)),
    ))
    add("second-interview", SourceKind.INTERVIEW, "Núria Sol · Entrevista",
        "es", "« Sólo probamos el obturador durante el ensayo. »")
    add("switch-manual-a", SourceKind.OFFICIAL_DOCUMENTATION, "CINDER-10 Compatibility",
        "switch-a", "CINDER-10 optical bypass works with this firmware.", version="1.1")
    add("switch-manual-b", SourceKind.OFFICIAL_DOCUMENTATION, "CINDER-10 Compatibility",
        "switch-b", "CINDER-10 optical bypass fails with this firmware.", version="1.1")
    add("projector-appendix", SourceKind.MANUFACTURER, "ORBITAL throw ratio",
        "throw", "Select the 1.20–1.40:1 lens only with the documented mount. See Section 4.")
    add("mux-procedure", SourceKind.OFFICIAL_DOCUMENTATION, "HUSH-16 Startup",
        "mux", "Set DIP switch seven to off for startup only.")
    add("deck-procedure", SourceKind.OFFICIAL_DOCUMENTATION, "LILAC Deck Preflight",
        "deck", "A checksum mismatch requires manual confirmation before playback.")
    add("bench-log", SourceKind.REPRODUCED_TEST, "SABLE Video Lab Log",
        "log", "The measured HDMI jitter was 0.4 ms at 24 °C.")
    add("caption", SourceKind.EVENT, "Marea Opening Night",
        "marea", "The scheduled opening was 11 June and the booking changed on 8 June.")
    add("shutter", SourceKind.MANUFACTURER, "CRANE Shutter Notes",
        "shutter", "At 25 fps, the 180° shutter profile is restricted to continuous lighting.")
    add("converter", SourceKind.OFFICIAL_DOCUMENTATION, "LOTUS-9 Converter",
        "converter", "BI-L24 accepts single-link input only in replica mode.", version="8.0.2")
    study = (
        "# Night Weave Methods\n\n"
        + "The training-free synthetic study lists all of its sampling assumptions for high-variance inputs. " * 9
        + "\n\nThe reported standard error applies to the simulated cohort alone.\n"
    )
    docs.extend(_document(
        "study", SourceKind.ACADEMIC, study,
        (("study-intro", "The assumptions describe high-variance inputs.", None),
         ("study", "The standard error applies to the simulated cohort alone.", None)),
    ))
    add("clinic", SourceKind.ACADEMIC, "Narrow Atlas Protocol",
        "clinic", "The planar model assumes a fixed optical center.")
    add("stack", SourceKind.MANUFACTURER, "TESSER Display Grid",
        "stack", "Maximum current is a nominal laboratory rating, subject to derating.")
    add("aerial", SourceKind.EVENT, "Aerial Foil Programme",
        "aerial", "The commissioned duo used the alias Tin Tide on the later evening slot.")
    # A competent fixed-window reader can find ordinary in-body queries too.
    add("linecheck", SourceKind.OFFICIAL_DOCUMENTATION, "Line check",
        "slate", "The synthetic line-check slate remains visible for 3 seconds.")
    add("schedule", SourceKind.EVENT, "Tech schedule", "doors", "Doors open at 17:00 on Saturday only.")
    # An approved collection can be larger than any given request. Filler sections are never sent.
    for i in range(24):
        add(f"padding-{i}", SourceKind.OFFICIAL_DOCUMENTATION, f"Document appendix {i}",
            f"padding-{i}", (f"Filler appendix unit {i} describing synthetic rehearsal background and layout. " * 22).strip(),
            statement=f"Synthetic appendix item {i}.", limitations="No operational decision.")
    add("load-report", SourceKind.REPRODUCED_TEST, "Oversized proof packet", "oversize",
        "Ultra-test bound " + "The unit is fictional and observed only on the synthetic load. " * 97,
        statement="The Ultra-test record has many tied qualifications.")
    by_label = {item.claim.identifier: item.binding_id for item in docs}
    refs = (Reference(by_label["rivet"], by_label["ratings"], "Table 3"),)

    def case(name: str, query: str, label: str, version: str | None = None) -> Case:
        return Case(name, (Facet(name, query, version),), (by_label[label],))

    planned = (
        Case("exact_firmware_and_table", (Facet("reference", "RIVET-08 clock 59.94", "3.1"),),
             (by_label["rivet"],), (by_label["ratings"],)),
        case("historical_firmware", "RIVET-08 clock 60", "rivet-old", "2.8"),
        case("nested_heading", "RIVET-08 lock status blue", "rivet-lock", "3.1"),
        case("academic_caveat", "Quadra reflectance lux", "paper"),
        case("festival_schedule", "Lumen Circuit preliminary", "event"),
        case("accented_french", "Leonie Marquez boucle publique", "fr"),
        case("accented_spanish", "Nuria obturador ensayo", "es"),
        case("startup_switch", "HUSH-16 startup seven", "mux"),
        case("checksum", "LILAC checksum mismatch", "deck"),
        case("measurement", "SABLE jitter 0.4", "log"),
        case("dated_programme", "Marea booking changed", "marea"),
        case("shutter_scope", "CRANE shutter continuous lighting", "shutter"),
        case("compound_identifier", "LOTUS-9 BI-L24 replica", "converter", "8.0.2"),
        case("research_error", "Night Weave standard error", "study"),
        case("optical_center", "Narrow Atlas planar center", "clinic"),
        case("nominal_rating", "TESSER nominal derating", "stack"),
        case("performance_alias", "Aerial Foil Tin Tide", "aerial"),
        case("in_body_line_check", "line-check slate", "slate"),
        case("in_body_doors", "doors open 17 Saturday", "doors"),
        Case("multi_document", (Facet("artwork", "Lumen Circuit Teal"), Facet("condition", "Quadra matte canvas")),
             (by_label["event"], by_label["paper"])),
        Case("manual_disagreement", (Facet("bypass", "CINDER-10 optical bypass", "1.1"),),
             status="abstain", facet_status="differing_reviewed_statements"),
        Case("missing_referenced_section", (Facet("throw", "ORBITAL throw documented mount"),),
             status="abstain", facet_status="unresolved_reference"),
        Case("unknown_feature", (Facet("feature", "AURORA quantum rack"),), status="abstain", facet_status="missing_evidence"),
        Case("unknown_version", (Facet("feature", "LOTUS-9 replica", "8.1.0"),),
             status="abstain", facet_status="missing_evidence"),
        Case("insufficient_budget", (Facet("oversized", "Ultra-test bound"),), status="context_budget_exceeded",
             budget=1100),
    )
    return tuple(docs), refs, planned


def evaluate(repeats: int = 5) -> dict:
    if type(repeats) is not int or not 1 <= repeats <= 30:
        raise ValueError("invalid_benchmark_repeats")
    evidence, refs, cases = fixtures()
    approved = {item.binding_id: item for item in evidence}
    rows = {}
    for mode in Strategy:
        queries = []
        all_ms = []
        for case in cases:
            request = Request(case.facets, refs, case.budget, 256)
            for _ in range(repeats):
                start = time.perf_counter()
                result = assemble(evidence, request, strategy=mode)
                all_ms.append((time.perf_counter() - start) * 1000)
            hits = [facet.ranked_ids.index(target) + 1 if target in facet.ranked_ids else 0
                    for facet, target in zip(result.facets, case.expected)]
            passages = json.loads(result.context)["excerpts"] if result.context else []
            expected = set(case.expected + case.required)
            relevant = sum(item["id"] in expected for item in passages)
            exact = sum(item["passage"] == approved[item["id"]].passage
                        and item["citation"] == asdict(approved[item["id"]].citation)
                        for item in passages)
            correct = (case.status == result.status and expected <= {item["id"] for item in passages}
                       and (case.facet_status is None or result.facets[0].status == case.facet_status))
            queries.append({"case": case.name, "ranks": hits, "status": result.status, "passed": correct,
                            "bytes": result.used, "passages": len(passages), "relevant": relevant, "exact": exact})
        ranks = [rank for query in queries for rank in query["ranks"]]
        citations = sum(row["passages"] for row in queries)
        rows[mode.value] = {
            "cases_passed": sum(query["passed"] for query in queries), "cases_total": len(queries),
            "positive_facets": len(ranks), "hit_at_5": round(sum(0 < rank <= 5 for rank in ranks) / len(ranks), 4),
            "mrr": round(sum(1 / rank for rank in ranks if rank) / len(ranks), 4),
            "citation_precision": round(sum(row["relevant"] for row in queries) / citations, 4) if citations else None,
            "exact_passage_and_locator_ratio": round(sum(row["exact"] for row in queries) / citations, 4) if citations else None,
            "latency_p95_ms_including_index_build": round(sorted(all_ms)[math.ceil(len(all_ms) * .95) - 1], 3),
            "median_successful_context_bytes": statistics.median(row["bytes"] for row in queries if row["bytes"]),
            "queries": queries,
        }
    return {"schema": 1, "synthetic": True, "repeats": repeats, "records": len(evidence),
            "corpus_passage_bytes": sum(len(item.passage.encode()) for item in evidence), "strategies": rows}


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2, sort_keys=True))
