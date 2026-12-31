"""Measure local sessions and reduce private answers to allowlisted events."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import resource
import tempfile
from threading import Event as CancelEvent
from time import monotonic_ns
from typing import Protocol, TypedDict

from .authority import Authority, SourceAuthority as Pin
from .benchmark_cases import Case, Document, Reply, judge, speech_errors, suite_digest
from .benchmark_metrics import Backend, Budget, Code, Device, Event, Family, License, Outcome, Phase, Quantization, Task, run_id
from .evidence import Claim, Evidence
from .policy import Grant
from .retrieval_catalog import Catalog, CatalogEntry, SourceAuthority, SourceMetadata, link_id
from .retrieval_index import Filters, Mode, RetrievalIndex, Scope
from .retrieval_ranking import LocalEmbedder


class Failure(Exception):
    def __init__(self, code: Code):
        self.code = code
        super().__init__(code.value)


@dataclass(frozen=True)
class Profile:
    family: Family
    backend: Backend
    device: Device
    context_limit: int
    modalities: frozenset[Task]
    artifact_sha256: str | None = None
    runtime_sha256: str | None = None
    license: License | None = None
    quantization: Quantization | None = None


@dataclass(frozen=True)
class Limits:
    wall_seconds: int = 20
    output_tokens: int = 256
    memory_mib: int = 4096
    vram_mib: int = 0
    workers: int = 1
    retries: int = 0

    def __post_init__(self) -> None:
        for value, lower, upper in (
            (self.wall_seconds, 1, 3600), (self.output_tokens, 1, 4096),
            (self.memory_mib, 128, 1_048_576), (self.workers, 1, 2), (self.retries, 0, 1),
            (self.vram_mib, 0, 1_048_576),
        ):
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError("invalid_limits")


@dataclass(frozen=True)
class Work:
    case: Case
    passages: tuple[Document, ...]


@dataclass(frozen=True)
class Observation:
    reply: Reply
    input_tokens: int | None = None
    output_tokens: int | None = None
    first_token_us: int | None = None
    decode_us: int | None = None
    peak_rss_bytes: int | None = None
    peak_vram_bytes: int | None = None
    sampled_swap_bytes: int | None = None
    cache_hit: bool | None = None


class Session(Protocol):
    def ready(self, deadline_ns: int) -> None: ...
    def run(self, work: Work, deadline_ns: int) -> Observation: ...
    def close(self) -> None: ...


Factory = Callable[[int], Session]


class Quality(TypedDict, total=False):
    citations: int
    correct_citations: int
    hit_at_5: bool | None
    critical_citation_error: bool
    speech_reference_words: int
    speech_word_errors: int


class FixtureLineage:
    def __init__(self, ids: frozenset[str]):
        self.ids = ids

    def current_stamp(self, context, hit, entry):
        return entry.id if entry.id in self.ids else None


class RetrievalBaseline:
    """Build and query the real scoped FTS5 index using approved fixture text."""

    def __init__(self, documents: tuple[Document, ...], directory: Path, deadline_ns: int,
                 *, embedder: LocalEmbedder | None = None) -> None:
        self.documents = documents
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.directory = tempfile.TemporaryDirectory(dir=directory)
        try:
            if len(documents) > 200 or len({doc.label for doc in documents}) != len(documents):
                raise ValueError("invalid_benchmark_corpus")
            grants: list[Grant] = []
            entries = []
            admitted = []
            claims = []
            self._labels: dict[str, Document] = {}
            for number, doc in enumerate(documents, 1):
                ref = f"synthetic-or-approved-{number}"
                evidence = Evidence(ref, "r1", "benchmark excerpt", doc.passage, "public", doc.version)
                assertion = Claim(f"fixture-{number}", "Reviewed fixture excerpt", "fact", doc.version)
                grants.extend(Grant(ref, "r1", "benchmark-editor", "editor", "benchmark", action,
                                    now + timedelta(days=1), True)
                              for action in ("intake", "review", "index", "retrieve"))
                src = SourceMetadata(
                    ref, "r1", f"local:benchmark/{number}", "Local benchmark fixture",
                    SourceAuthority.REVIEWED_REFERENCE, "und", now.date(), sha256(doc.passage.encode()).hexdigest(),
                )
                entries.append(CatalogEntry(assertion.digest, evidence.id, src))
                admitted.append(evidence)
                claims.append(assertion)
                self._labels[evidence.id] = doc
            authority = Authority({"benchmark-editor": "editor"}, grants=tuple(grants), clock=lambda: now)
            self.context = authority.context("benchmark-editor", "benchmark")
            for assertion, evidence in zip(claims, admitted, strict=True):
                authority.set_source(Pin(evidence.source_ref, evidence.revision, "public", frozenset({evidence.id})))
                authority.register_claim(assertion)
                raw = json.dumps({"locator": evidence.locator, "passage": evidence.passage,
                                  "version": evidence.version}).encode()
                if authority.intake(self.context, evidence.source_ref, evidence.revision, raw) is None:
                    raise ValueError("invalid_benchmark_corpus")
                if not authority.record_review(self.context, assertion, evidence.id, "supported"):
                    raise ValueError("invalid_benchmark_corpus")
            self.claims = tuple(claims)
            keys = frozenset(link_id(item.claim_digest, item.evidence_id) for item in entries)
            self.catalog = Catalog(tuple(entries), FixtureLineage(keys))
            self.index = RetrievalIndex(Path(self.directory.name), Scope.from_context(self.context, "public"), embedder=embedder)
            self.index.rebuild(self.context, self.claims, self.catalog)
            if monotonic_ns() >= deadline_ns:
                raise Failure(Code.TIMEOUT)
        except BaseException:
            self.directory.cleanup()
            raise

    def ready(self, deadline_ns: int) -> None:
        if monotonic_ns() >= deadline_ns:
            raise Failure(Code.TIMEOUT)

    def retrieve(self, case: Case, *, mode: Mode = Mode.LEXICAL) -> tuple[Document, ...]:
        result = self.index.query(case.prompt, self.claims, self.context, self.catalog,
                                  mode=mode, filters=Filters(version=case.version))
        return tuple(self._labels[item.evidence_id] for item in result.citations)

    def run(self, work: Work, deadline_ns: int) -> Observation:
        self.ready(deadline_ns)
        if work.case.task in {Task.VISION, Task.SPEECH}:
            reply = Reply(abstain=True)
        else:
            matches = self.retrieve(work.case)
            reply = Reply(
                "\n".join(doc.passage for doc in matches) if work.case.task not in {Task.EMBEDDING, Task.RERANKING} else "",
                tuple(doc.label for doc in matches), not matches,
            )
        self.ready(deadline_ns)
        # Linux reports KiB. macOS reports bytes. This is a process high-water mark.
        import sys

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        swap = None
        if sys.platform == "linux":
            try:
                with Path("/proc/self/status").open(encoding="ascii") as stream:
                    swap = next((int(line.split()[1]) * 1024 for line in stream if line.startswith("VmSwap:")), None)
            except OSError:
                pass
        return Observation(reply, peak_rss_bytes=rss * (1024 if sys.platform == "linux" else 1),
                           sampled_swap_bytes=swap)

    def close(self) -> None:
        self.directory.cleanup()


def _us(start: int) -> int:
    return max(0, (monotonic_ns() - start) // 1000)


def run_benchmark(
    profile: Profile, cases: tuple[Case, ...], documents: tuple[Document, ...], factory: Factory | None,
    limits: Limits, budget: Budget, *, prepare: Callable[[Case], tuple[Document, ...]] | None = None,
    approved_suite_sha256: str | None = None, cancel: CancelEvent | None = None,
) -> tuple[Event, ...]:
    if any(case.split not in {"synthetic", "approved_held_out"} for case in cases):
        raise ValueError("unknown_evaluation_split")
    if any(case.split != "synthetic" for case in cases) and approved_suite_sha256 != suite_digest(cases, documents):
        raise PermissionError("held_out_approval_required")
    allowed_documents = {doc.label: doc for doc in documents}
    if len(allowed_documents) != len(documents):
        raise ValueError("duplicate_benchmark_document")
    enqueued = monotonic_ns()
    cancelled = cancel if cancel is not None else CancelEvent()

    def slot(assigned: tuple[Case, ...]) -> tuple[Event, ...]:
        result = []
        session: Session | None = None
        try:
            for case in assigned:
                identity = run_id()
                queue = _us(enqueued)
                base = Event(
                    identity, case.task, profile.family, profile.backend, profile.device,
                    Phase.UNMEASURED, Outcome.UNMEASURED, Code.UNSUPPORTED, False,
                    artifact_sha256=profile.artifact_sha256, runtime_sha256=profile.runtime_sha256,
                    license=profile.license, quantization=profile.quantization, context_limit=profile.context_limit,
                    workers=limits.workers, queue_us=queue, local_microunits_per_second=budget.rate,
                )
                if cancelled.is_set():
                    result.append(replace(base, code=Code.CANCELLED))
                    continue
                if factory is None or case.task not in profile.modalities or (
                    case.task is Task.SPEECH and case.media is None
                ):
                    result.append(replace(base, code=Code.ARTIFACT if factory is None else Code.UNSUPPORTED))
                    continue
                for attempt in range(1, limits.retries + 2):
                    reservation = (identity, attempt)
                    if not budget.reserve(reservation, limits.wall_seconds * 1_000_000):
                        result.append(replace(base, attempt=attempt, outcome=Outcome.DENIED, code=Code.BUDGET))
                        break
                    start = monotonic_ns()
                    deadline = start + limits.wall_seconds * 1_000_000_000
                    phase = Phase.COLD if session is None else Phase.WARM
                    startup = None
                    observed = None
                    quality: Quality = {}
                    executed = False
                    failure = None
                    try:
                        if session is None:
                            session = factory(deadline)
                        else:
                            session.ready(deadline)
                        startup = _us(start)
                        selected = prepare(case) if prepare else documents
                        if any(allowed_documents.get(item.label) != item for item in selected):
                            raise Failure(Code.EVIDENCE)
                        if cancelled.is_set():
                            raise Failure(Code.CANCELLED)
                        if monotonic_ns() >= deadline:
                            raise Failure(Code.TIMEOUT)
                        executed = True
                        observed = session.run(Work(case, selected), deadline)
                        if cancelled.is_set():
                            raise Failure(Code.CANCELLED)
                        if monotonic_ns() >= deadline:
                            raise Failure(Code.TIMEOUT)
                        if observed.output_tokens is not None and observed.output_tokens > limits.output_tokens:
                            raise Failure(Code.TOKENS)
                        if observed.peak_rss_bytes is not None and observed.peak_rss_bytes > limits.memory_mib * 1024**2:
                            raise Failure(Code.MEMORY)
                        if limits.vram_mib and observed.peak_vram_bytes is not None and (
                            observed.peak_vram_bytes > limits.vram_mib * 1024**2
                        ):
                            raise Failure(Code.MEMORY)
                        allowed = frozenset(doc.label for doc in selected)
                        reason = judge(case, observed.reply, allowed)
                        expected = set(case.expected_citations)
                        citations = observed.reply.cited
                        quality = {
                            "citations": len(citations), "correct_citations": len(expected.intersection(citations)),
                            "hit_at_5": bool(expected.intersection(citations[:5])) if expected else None,
                            "critical_citation_error": bool(set(citations) - allowed or case.abstain and citations),
                        }
                        if case.task is Task.SPEECH and case.required:
                            count, errors = speech_errors(case.required[0], observed.reply.text)
                            quality["speech_reference_words"] = count
                            quality["speech_word_errors"] = errors
                        outcome = Outcome.ACCEPTED if reason is Code.ACCEPTED else Outcome.REJECTED
                    except KeyboardInterrupt:
                        cancelled.set()
                        reason, outcome, failure = Code.CANCELLED, Outcome.ERROR, True
                    except Failure as exc:
                        reason, outcome, failure = exc.code, Outcome.ERROR, True
                    except Exception:
                        reason, outcome, failure = Code.RUNTIME, Outcome.ERROR, True
                    if failure:
                        observed = None
                        if session is not None:
                            session.close()
                            session = None
                    wall = _us(start)
                    amount = budget.settle(reservation, wall)
                    event = replace(base, attempt=attempt, phase=phase, executed=executed, outcome=outcome,
                                    code=reason, startup_us=startup, wall_us=wall,
                                    estimated_local_microunits=amount, **quality)
                    if observed is not None:
                        event = replace(
                            event, input_tokens=observed.input_tokens, output_tokens=observed.output_tokens,
                            first_token_us=observed.first_token_us, decode_us=observed.decode_us,
                            peak_rss_bytes=observed.peak_rss_bytes, peak_vram_bytes=observed.peak_vram_bytes,
                            sampled_swap_bytes=observed.sampled_swap_bytes, cache_hit=observed.cache_hit,
                        )
                    result.append(event)
                    if reason is Code.CANCELLED:
                        break
                    if not failure or reason not in {Code.TIMEOUT, Code.RUNTIME}:
                        break
        finally:
            if session is not None:
                session.close()
        return tuple(result)

    if limits.workers == 1:
        return slot(cases)
    with ThreadPoolExecutor(max_workers=limits.workers) as pool:
        pending = [pool.submit(slot, cases[index::limits.workers]) for index in range(limits.workers)]
        try:
            groups = [worker.result() for worker in pending]
        except KeyboardInterrupt:
            cancelled.set()
            groups = [worker.result() for worker in pending]
    return tuple(event for group in groups for event in group)
