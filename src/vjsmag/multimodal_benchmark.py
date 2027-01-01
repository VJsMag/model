"""Reproducible, synthetic evaluation of the local multimodal index."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from math import ceil, log2
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter
from typing import Any

from .decision_journal import DecisionJournal, EvidenceBinding, ReviewerRole
from .lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord, Finding,
    Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from .multimodal_index import Entry, material, rebuild, review
from .multimodal_rank import Mode, Query, Ref
from .multimodal_types import Channel, Feature, Interval, Modality, Observation, Region, Vector, commitment
from .rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsScope, Use
from .workstation_files import encode, json_private


REVIEWER = "synthetic-reviewer"
ROSTER = {REVIEWER: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS})}
SCOPE = RightsScope(Use.INDEX, "CA", "multimodal-index", "synthetic-evaluation")
NOW = datetime(2026, 9, 20, tzinfo=timezone.utc)

_TOPICS = (
    ("genlock reference", "shared phase", "lock a video wall", "reference pulse"),
    ("MIDI clock", "tempo messages", "keep controllers in step", "tempo pulse"),
    ("edge blending", "projector overlap", "soften the seam", "feather zones"),
    ("NDI discovery", "enumerate video feeds", "find network cameras", "sender announcement"),
    ("LTC timecode", "coded timing sound", "align isolated recorders", "time signal"),
    ("chroma key", "color matte", "remove green backdrop", "key spill"),
    ("DXV3 playback", "intra-frame decoding", "speed up media decks", "codec profile"),
    ("LED addressing", "cabinet mapping", "order display tiles", "panel sequence"),
    ("OSC control", "addressed messages", "change animation parameters", "control packet"),
    ("white balance", "neutral reference", "remove color cast", "gray card"),
)
_LABELS = {
    Modality.IMAGE: "diagram companion still of {topic}",
    Modality.DIAGRAM: "patch drawing for {topic}",
    Modality.AUDIO: "measured cue envelope for {topic}",
    Modality.FRAME: "rehearsal frame illustrating {topic}",
    Modality.CAPTION: "{topic} marked in the test captions",
    Modality.OBSERVATION: "{topic} logged in rehearsal",
}
_KINDS = {Modality.IMAGE: MediaKind.ARTWORK, Modality.DIAGRAM: MediaKind.PUBLICATION,
          Modality.FRAME: MediaKind.FOOTAGE, Modality.AUDIO: MediaKind.RECORDING,
          Modality.CAPTION: MediaKind.CAPTIONS, Modality.OBSERVATION: MediaKind.FOOTAGE}
_CHANNEL = {Modality.IMAGE: Channel.VISUAL, Modality.DIAGRAM: Channel.VISUAL, Modality.FRAME: Channel.VISUAL,
            Modality.AUDIO: Channel.AUDIO}


def _key(name: str) -> RevisionKey:
    return RevisionKey("synthetic-multimodal", name, "1")


def _synthetic_vector(i: int, modality: Channel, space: str) -> Vector:
    # Hand-authored stand-ins for a shared aligned space. They confer no information about model accuracy.
    coordinates = tuple(1.0 if column == i else .03 for column in range(len(_TOPICS)))
    return Vector(commitment(["synthetic-not-a-model", space]), space, modality, coordinates)


def _grant(journal: DecisionJournal, component: MediaRevision, scope: RightsScope, use: Use) -> None:
    journal.add_grant(RightsGrant(component.key.identifier + "-" + use, component.key, "fixture-holder",
                                  RightsScope(use, scope.territory, scope.platform, scope.purpose, scope.article_ref),
                                  Consent.ALLOW, NOW - timedelta(days=1), NOW + timedelta(days=1),
                                  "synthetic-grant", "urn:fixture:grant"), reviewer=REVIEWER)


def _source(journal: DecisionJournal, name: str, kind: MediaKind, scope: RightsScope) -> tuple[SourceRevision, MediaRevision]:
    source = SourceRevision(_key(name + "-source"), "urn:fixture:" + name, SourceKind.OFFICIAL_DOCUMENTATION
                            if kind is MediaKind.WORK else SourceKind.REPRODUCED_TEST, "Synthetic fixture",
                            commitment(name), "en", product_version="2.1" if kind is MediaKind.WORK else None)
    component = MediaRevision(_key(name + "-component"), source.key, kind, (), ("fixture-holder",), synthetic=True)
    journal.add_source(source, reviewer=REVIEWER)
    journal.add_media(component, reviewer=REVIEWER)
    for use in (Use.INDEX, Use.VIEW, Use.EMBED) + ((Use.QUOTE,) if kind is MediaKind.CAPTIONS else ()):
        _grant(journal, component, scope, use)
    return source, component


def _document(journal: DecisionJournal, i: int, topic: str, scope: RightsScope) -> Ref:
    name = f"doc-{i}"
    source, component = _source(journal, name, MediaKind.WORK, scope)
    label = f"{topic} documented setup and technical reference"
    claim = ClaimRevision(_key(name + "-claim"), label, ClaimKind.FACT, ClaimScope.TECHNICAL, product_version="2.1")
    evidence = EvidenceRecord(EvidenceKey(source.key, name, "editor", "fixture", 1, "doc"),
                              Locator(LocatorKind.PAGE, "Configuration", 3, 3 + len(label), 3), label)
    evidence_id = journal.add_evidence(evidence, reviewer=REVIEWER)
    journal.add_claim(claim, reviewer=REVIEWER)
    journal.add_review(Review(name, claim.key, evidence_id, Finding.SUPPORTS, Confidence.HIGH, "Synthetic assessment"),
                       reviewer=REVIEWER)
    return Modality.DOCUMENT, journal.bind_evidence(EvidenceBinding(claim.key, evidence_id, component.key), reviewer=REVIEWER)


def _media(journal: DecisionJournal, i: int, modality: Modality, topic: str, cue: str, scope: RightsScope) -> Ref:
    name = f"{i}-{modality}"
    source, component = _source(journal, name, _KINDS[modality], scope)
    region = Region(640, 360, 12, 16, 280, 215) if modality in _CHANNEL and modality is not Modality.AUDIO else None
    interval = None if modality in {Modality.IMAGE, Modality.DIAGRAM} else Interval(
        0, 100 + i, 101 + i if modality is Modality.FRAME else 120 + i, 1001, 30000,
        100 + i if modality is Modality.FRAME else None,
    )
    features = (Feature("onset_strength", .35, "normalized"),) if modality is Modality.AUDIO else ()
    record = Observation(_key(name), source.key, component.key, source.snapshot_sha256, modality,
                         _LABELS[modality].format(topic=topic), (cue,), region, interval, features)
    return modality, journal.add_observation(record, reviewer=REVIEWER)


def corpus(journal: DecisionJournal, scope: RightsScope = SCOPE) -> tuple[tuple[Entry, ...], tuple[dict[Modality, Ref], ...]]:
    gold = []
    anchors: dict[Ref, tuple[Vector, ...]] = {}
    for i, (topic, _, _, cue) in enumerate(_TOPICS):
        group = {Modality.DOCUMENT: _document(journal, i, topic, scope)}
        for modality in _LABELS:
            group[modality] = _media(journal, i, modality, topic, cue, scope)
        for modality, ref in group.items():
            channel = _CHANNEL.get(modality, Channel.TEXT)
            space = "synthetic-audio" if channel is Channel.AUDIO else "synthetic-image-text"
            anchors[ref] = (_synthetic_vector(i, channel, space),)
        gold.append(group)
    with journal.multimodal_access(tuple(anchors), scope, frozenset(anchors)) as active:
        entries = tuple(Entry(ref, material(active[ref].record).basis, bundle) for ref, bundle in anchors.items())
    return entries, tuple(gold)


@dataclass(frozen=True)
class Case:
    topic: int
    wording: str
    groups: tuple[Modality, ...]
    filter: tuple[Modality, ...] = ()


def _cases() -> tuple[Case, ...]:
    cross = (Modality.DOCUMENT, Modality.IMAGE, Modality.DIAGRAM, Modality.FRAME, Modality.AUDIO)
    cases: list[Case] = []
    for i, (topic, alias, task, cue) in enumerate(_TOPICS):
        cases.extend((
            Case(i, topic, cross), Case(i, f"{topic} in rehearsal", cross),
            Case(i, f"configuration for {topic}", (Modality.DOCUMENT, Modality.DIAGRAM)),
            Case(i, f"find examples of {alias}", cross), Case(i, f"how can I {task}", cross),
            Case(i, f"listen for {cue}", (Modality.AUDIO,), (Modality.AUDIO,)),
            Case(i, f"spoken or visual notes about {topic}", (Modality.CAPTION, Modality.OBSERVATION)),
            Case(i, f"show what happens around {alias}", (Modality.FRAME, Modality.OBSERVATION), (Modality.FRAME, Modality.OBSERVATION)),
            Case(i, f"find a still and patch drawing for {task}", (Modality.IMAGE, Modality.DIAGRAM), (Modality.IMAGE, Modality.DIAGRAM)),
            Case(i, f"external network footage of nonexistent event {i}", (), (Modality.FRAME,)),
        ))
    return tuple(cases)


def _score(root: Path, journal: DecisionJournal, gold: tuple[dict[Modality, Ref], ...],
           citations: dict[Ref, dict], name: str, mode: Mode, spaces: tuple[str, ...]) -> dict[str, Any]:
    cases = _cases()
    seconds, recalls, ndcgs, coverage = [], [], [], []
    total, located, relevant, negatives, abstained = 0, 0, 0, 0, 0
    for case in cases:
        query_vectors = tuple(_synthetic_vector(case.topic, Channel.TEXT, space) for space in spaces) if case.groups else ()
        request = Query(case.wording, case.filter, query_vectors, mode)
        out = root / "score-hit.json"
        start = perf_counter()
        review(root, journal, SCOPE, REVIEWER, request=request, output=out)
        seconds.append(perf_counter() - start)
        result = json_private(out)["hits"]
        out.unlink()
        hits = [(Modality(hit["modality"]), hit["id"]) for hit in result]
        expected = {gold[case.topic][kind] for kind in case.groups}
        total += len(hits)
        exact = [ref for hit, ref in zip(result, hits, strict=True) if hit["citation"] == citations[ref]]
        located += len(exact)
        relevant += sum(ref in expected for ref in exact)
        if not expected:
            negatives += 1
            abstained += not hits
            continue
        recalls.append(len(set(hits) & expected) / len(expected))
        ideal = sum(1 / log2(i + 2) for i in range(len(expected)))
        ndcgs.append(sum(1 / log2(i + 2) for i, ref in enumerate(hits) if ref in expected) / ideal)
        if len(expected) > 2:
            coverage.append(len(set(hits) & expected) >= 3)
    return {"condition": name, "queries": len(cases), "positive_queries": len(recalls), "negative_queries": negatives,
            "recall_at_5": round(sum(recalls) / len(recalls), 6), "ndcg_at_5": round(sum(ndcgs) / len(ndcgs), 6),
            "citation_precision": round(relevant / total, 6), "locator_accuracy": round(located / total, 6),
            "negative_abstentions": abstained,
            "cross_modal_coverage": round(sum(coverage) / len(coverage), 6),
            "p50_ms": round(median(seconds) * 1000, 3),
            "p95_ms": round(sorted(seconds)[ceil(.95 * len(seconds)) - 1] * 1000, 3)}


def evaluate(root: Path) -> dict:
    with DecisionJournal(root / "journal", reviewers=ROSTER, clock=lambda: NOW) as journal:
        entries, gold = corpus(journal)
        with journal.multimodal_access(tuple(e.ref for e in entries), SCOPE, frozenset()) as active:
            citations = {ref: material(access.record).citation for ref, access in active.items()}
            citations = {ref: json.loads(encode(citation)) for ref, citation in citations.items()}
        baseline = rebuild(root, journal, SCOPE, REVIEWER, tuple(Entry(entry.ref) for entry in entries))
        metadata = _score(root, journal, gold, citations, "metadata", Mode.METADATA, ())
        embedded = rebuild(root, journal, SCOPE, REVIEWER, entries)
        image = _score(root, journal, gold, citations, "image_text", Mode.HYBRID, ("synthetic-image-text",))
        audio = _score(root, journal, gold, citations, "audio", Mode.HYBRID, ("synthetic-audio",))
        fused = _score(root, journal, gold, citations, "fused", Mode.HYBRID, ("synthetic-image-text", "synthetic-audio"))
        balanced = _score(root, journal, gold, citations, "balanced_rerank", Mode.BALANCED,
                          ("synthetic-image-text", "synthetic-audio"))
    return {"schema": 1, "synthetic": True, "embedding_values": "hand-authored alignment fixtures",
            "model_inference": "NOT EXECUTED", "independent_held_out": "NOT EXECUTED",
            "metadata_bytes": baseline["index_bytes"], "with_embeddings_bytes": embedded["index_bytes"],
            "records": baseline["indexed"], "conditions": [metadata, image, audio, fused, balanced]}


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="vjsmag-multimodal-") as directory:
        print(encode(evaluate(Path(directory))).decode(), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
