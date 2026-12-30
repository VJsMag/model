"""Reproducible, text-only comparison of local retrieval strategies."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import tempfile
from time import perf_counter_ns

from .authority import Authority, Context, SourceAuthority as SourcePin
from .evidence import Claim, Evidence, Hit, stable_id
from .graph import Edge, GraphApproval
from .policy import Grant
from .retrieval_catalog import Catalog, CatalogEntry, GraphNode, SourceAuthority, SourceMetadata
from .retrieval_index import Filters, Mode, RetrievalIndex, Scope
from .retrieval_ranking import RerankPassage, words


@dataclass(frozen=True)
class Case:
    id: str
    query: str
    expected: tuple[str, ...]
    split: str = "synthetic"
    filters: Filters = Filters()


@dataclass(frozen=True)
class HeldOutApproval:
    reviewer: str
    suite_digest: str


def suite_digest(cases: tuple[Case, ...]) -> str:
    return stable_id("held-out-retrieval-v1", json.dumps(
        [asdict(case) for case in sorted(cases, key=lambda item: item.id)], default=str, sort_keys=True,
    ))


def evaluate_modes(
    engines: Mapping[Mode, RetrievalIndex], claims: tuple[Claim, ...], context: Context, catalog: Catalog,
    cases: tuple[Case, ...], sizes: Mapping[Mode, int], *, held_out_approval: HeldOutApproval | None = None,
) -> dict:
    if len({case.id for case in cases}) != len(cases) or any(
        case.split not in {"synthetic", "held_out"} or len(case.expected) != len(set(case.expected)) for case in cases
    ):
        raise ValueError("invalid_evaluation_cases")
    selected = tuple(case for case in cases if case.split == "held_out")
    allowed_held_out = bool(
        held_out_approval and held_out_approval.reviewer.strip()
        and held_out_approval.suite_digest == suite_digest(selected)
    )
    sample_sets = {
        "synthetic": tuple(case for case in cases if case.split == "synthetic"),
        "approved_held_out": selected if allowed_held_out else (),
    }
    report: dict = {"held_out_provided": len(selected),
                    "held_out_not_executed": 0 if allowed_held_out else len(selected)}
    for split, samples in sample_sets.items():
        modes = {}
        for mode, engine in engines.items():
            durations = []
            positives = hits = relevant = cited = correct = expected_abstention_with_citations = 0
            invalid_citations = operational_abstentions = 0
            reciprocal = recall = ndcg = 0.0
            for case in samples:
                started = perf_counter_ns()
                outcome = engine.query(case.query, claims, context, catalog, mode=mode, filters=case.filters)
                durations.append((perf_counter_ns() - started) / 1e6)
                operational_abstentions += outcome.status == "abstain" and outcome.reason != "insufficient_evidence"
                trusted = {(hit.claim.digest, hit.evidence.id): hit.evidence for hit in outcome.hits}
                seen: set[str] = set()
                ranked = []
                for item in outcome.citations[:5]:
                    evidence = trusted.get((item.claim_digest, item.evidence_id))
                    valid = (
                        evidence is not None and item.source_ref == evidence.source_ref
                        and item.source_revision == evidence.revision and item.locator == evidence.locator
                        and 0 <= item.start < item.end <= len(evidence.passage)
                        and item.text == evidence.passage[item.start:item.end]
                    )
                    invalid_citations += not valid
                    ranked.append(valid and item.evidence_id in case.expected and item.evidence_id not in seen)
                    seen.add(item.evidence_id)
                count = sum(ranked)
                cited += len(ranked)
                correct += count
                if case.expected:
                    positives += 1
                    relevant += len(case.expected)
                    hits += bool(count)
                    recall += count / len(case.expected)
                    reciprocal += next((1 / rank for rank, match in enumerate(ranked, 1) if match), 0.0)
                    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(5, len(case.expected)) + 1))
                    ndcg += sum(1 / math.log2(rank + 1) for rank, match in enumerate(ranked, 1) if match) / ideal
                else:
                    expected_abstention_with_citations += bool(ranked)
            modes[mode.value] = {
                "executed": len(samples),
                "positive_cases": positives,
                "relevant_evidence": relevant,
                "cited": cited,
                "expected_abstention_with_citations": expected_abstention_with_citations,
                "invalid_citations": invalid_citations,
                "operational_abstentions": operational_abstentions,
                "hit_at_5": hits / positives if positives else None,
                "recall_at_5": recall / positives if positives else None,
                "mrr_at_5": reciprocal / positives if positives else None,
                "ndcg_at_5": ndcg / positives if positives else None,
                "citation_precision": correct / cited if cited else None,
                "p95_ms": sorted(durations)[math.ceil(.95 * len(durations)) - 1] if durations else None,
                "index_bytes": sizes[mode] if samples else None,
            }
        report[split] = modes
    return report


# Fictional records. Synonym pairs supply a deterministic offline adapter
# baseline, independently of any sentence-transformer installation.
TOPICS = (
    ("Sónarix lucid projection", "sonarix", "luminous", "prism"),
    ("XR-7400 switcher", "switcher", "multiplexer", "patchbay"),
    ("Kineframe 3.14 playback", "kineframe", "sequencer", "celstack"),
    ("Séndula festival programme", "sendula", "gathering", "tentline"),
    ("Pulsár routing protocol", "pulsar", "handoff", "fiberlane"),
    ("Lúmena archive credits", "lumena", "attribution", "cardstock"),
    ("Velócity tracking at 01:02:09", "tracking", "motion", "keyframe"),
    ("Asterline hardware monitor", "asterline", "display", "backplate"),
    ("Moirélab calibration", "moirelab", "alignment", "greycard"),
    ("Brumevox media guide", "brumevox", "handbook", "docstand"),
)


class SyntheticEmbedder:
    fingerprint = "synthetic-one-hot-v1"
    dimensions = len(TOPICS)

    def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        output = []
        for text in texts:
            tokens = set(words(text))
            output.append(tuple(float(anchor in tokens or synonym in tokens)
                                for _, anchor, synonym, _ in TOPICS))
        return tuple(output)

    def score(self, query: str, passages: tuple[RerankPassage, ...]) -> tuple[float, ...]:
        targets = self.embed((query,))[0]
        return tuple(sum(a * b for a, b in zip(targets, vector, strict=True))
                     for vector in self.embed(tuple(item.text for item in passages)))


class SyntheticLineage:
    def __init__(self) -> None:
        self.active: set[str] = set()

    def current_stamp(self, context: Context, hit: Hit, entry: CatalogEntry) -> str | None:
        return entry.id if entry.id in self.active else None


def synthetic_fixture() -> tuple[Context, tuple[Claim, ...], Catalog, tuple[Case, ...]]:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    grants: list[Grant] = []
    claims = []
    entries = []
    nodes: list[GraphNode] = []
    relations = []
    admitted = []
    cases = []
    lineage = SyntheticLineage()
    for index, (passage, anchor, synonym, graph_alias) in enumerate(TOPICS, 1):
        ref = f"synthetic-{index}"
        version = "3.14" if index == 3 else None
        evidence = Evidence(ref, "r1", "section 1", passage, "public", version)
        claim = Claim(f"claim-{index}", f"Synthetic claim for {anchor}", "fact", version)
        source = SourceMetadata(
            ref, evidence.revision, f"https://example.invalid/{ref}", "Synthetic manual",
            SourceAuthority.OFFICIAL, "en", date(2026, 1, 1), sha256(passage.encode()).hexdigest(),
            date(2025, 1, 1),
        )
        entry = CatalogEntry(claim.digest, evidence.id, source, ("信号同期",) if index == 5 else ())
        nodes.extend((
            GraphNode(f"node-{index}-topic", "topic", f"https://example.invalid/topic-{index}", entry.id, (graph_alias,)),
            GraphNode(f"node-{index}-manual", "tutorial", source.canonical_uri, entry.id),
        ))
        relations.append(GraphApproval(
            Edge(f"node-{index}-topic", "requires", f"node-{index}-manual", evidence.id), claim.digest,
        ))
        grants.extend(Grant(ref, evidence.revision, "fixture-editor", "editor", "retrieval-eval", action,
                            now + timedelta(days=1), True)
                      for action in ("intake", "review", "index", "retrieve", "infer"))
        admitted.append(evidence)
        claims.append(claim)
        entries.append(entry)
        lineage.active.add(entry.id)
        queries = [
            anchor, anchor.upper(), f"{anchor} reference", f"check {anchor}",
            passage, f"manual {anchor}", synonym, f"{synonym} help", graph_alias,
        ]
        for number, query in enumerate(queries):
            cases.append(Case(f"positive-{index}-{number}", query, (evidence.id,)))
        cases.append(Case(f"abstain-{index}", f"unknownunrelated{chr(96 + index)}", ()))
    authority = Authority({"fixture-editor": "editor"}, grants=tuple(grants),
                          graph_approvals=frozenset(relations), clock=lambda: now)
    context = authority.context("fixture-editor", "retrieval-eval")
    for claim, evidence in zip(claims, admitted, strict=True):
        authority.set_source(SourcePin(evidence.source_ref, evidence.revision, evidence.access, frozenset({evidence.id})))
        authority.register_claim(claim)
        attachment = json.dumps({"locator": evidence.locator, "passage": evidence.passage,
                                 "version": evidence.version}).encode()
        assert authority.intake(context, evidence.source_ref, evidence.revision, attachment) is not None
        assert authority.record_review(context, claim, evidence.id, "supported")
    return context, tuple(claims), Catalog(tuple(entries), lineage, tuple(nodes), tuple(relations)), tuple(cases)


def main() -> None:
    context, claims, catalog, cases = synthetic_fixture()
    with tempfile.TemporaryDirectory() as root:
        engines = {}
        sizes = {}
        for mode in Mode:
            adapter = SyntheticEmbedder() if mode is Mode.HYBRID else None
            engine = RetrievalIndex(Path(root) / mode.value, Scope.from_context(context, "public"),
                                    embedder=adapter, reranker=adapter)
            build = engine.rebuild(context, claims, catalog)
            engines[mode] = engine
            sizes[mode] = build.size_bytes
        print(json.dumps(evaluate_modes(engines, claims, context, catalog, cases, sizes), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
