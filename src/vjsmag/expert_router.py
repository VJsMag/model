"""Route approved evidence through specialists and a shared optional selector."""

from dataclasses import asdict, dataclass, field
import math
from time import monotonic
from typing import ContextManager, Protocol

from .decision_journal import Citation, DecisionJournal, WorkstationEvidence
from .expert_routing import Domain, Family, Intent, Request, RoutePlan, Task, plan, tokens
from .lineage import SourceKind, text
from .rights import RightsScope, Use
from .workstation_files import digest_value, encode


@dataclass(frozen=True)
class Specialist:
    domain: Domain
    intents: frozenset[Intent]
    authorities: frozenset[SourceKind]
    minimum_sources: int = 1
    confidence_floor: float = .72

    def __post_init__(self) -> None:
        if (type(self.domain) is not Domain or not self.intents or not self.authorities
                or any(type(value) is not Intent for value in self.intents)
                or any(type(value) is not SourceKind for value in self.authorities)
                or type(self.minimum_sources) is not int or not 1 <= self.minimum_sources <= 4
                or not .72 <= self.confidence_floor <= 1):
            raise ValueError("invalid_specialist")


TECHNICAL = frozenset({SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.MANUFACTURER, SourceKind.STANDARD, SourceKind.REPRODUCED_TEST})
CULTURAL = frozenset({SourceKind.ARTIST, SourceKind.EVENT, SourceKind.INTERVIEW, SourceKind.ACADEMIC, SourceKind.SPECIALIST})
DEFAULT_SPECIALISTS = (
    Specialist(Domain.VJ, frozenset({Intent.EXPLAIN, Intent.DIAGNOSE, Intent.PLAN, Intent.VERIFY}), TECHNICAL),
    Specialist(Domain.AV, frozenset(Intent), TECHNICAL),
    Specialist(Domain.PROJECTION, frozenset(Intent), TECHNICAL),
    Specialist(Domain.FILM, frozenset(Intent), TECHNICAL),
    Specialist(Domain.CODE, frozenset({Intent.EXPLAIN, Intent.DIAGNOSE, Intent.PLAN, Intent.VERIFY}), TECHNICAL),
    Specialist(Domain.HISTORY, frozenset({Intent.EXPLAIN, Intent.VERIFY}), CULTURAL),
    Specialist(Domain.JOURNALISM, frozenset({Intent.EXPLAIN, Intent.PLAN, Intent.VERIFY}), TECHNICAL | CULTURAL),
)


@dataclass(frozen=True)
class Entry:
    binding_id: str
    domain: Domain
    subject: str
    terms: tuple[str, ...]
    intents: frozenset[Intent]

    def __post_init__(self) -> None:
        digest_value(self.binding_id)
        text(self.subject, limit=128)
        if (type(self.domain) is not Domain or type(self.terms) is not tuple or not 1 <= len(self.terms) <= 24
                or not self.intents or any(type(value) is not Intent for value in self.intents)):
            raise ValueError("invalid_expert_entry")
        for value in self.terms:
            text(value, limit=80)


@dataclass(frozen=True)
class Limits:
    max_tasks: int = 4
    max_subjects: int = 3
    max_evidence: int = 12
    max_answer_bytes: int = 8192
    seconds: float = 4

    def __post_init__(self) -> None:
        for value, maximum in ((self.max_tasks, 4), (self.max_subjects, 4),
                               (self.max_evidence, 16), (self.max_answer_bytes, 16_384)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("invalid_expert_limits")
        if type(self.seconds) not in (int, float) or not math.isfinite(self.seconds) or not .05 <= self.seconds <= 30:
            raise ValueError("invalid_expert_deadline")


class EvidenceSource(Protocol):
    def open(self, ids: tuple[str, ...]) -> ContextManager[tuple[WorkstationEvidence, ...]]: ...


@dataclass(frozen=True)
class JournalSource:
    journal: DecisionJournal
    index: RightsScope
    view: RightsScope

    def __post_init__(self) -> None:
        if self.index.use is not Use.INDEX or self.view.use is not Use.VIEW:
            raise ValueError("expert_evidence_scope_required")
        if (self.index.territory, self.index.platform, self.index.purpose, self.index.article_ref) != (
            self.view.territory, self.view.platform, self.view.purpose, self.view.article_ref,
        ):
            raise ValueError("mixed_expert_evidence_scopes")

    def open(self, ids: tuple[str, ...]) -> ContextManager[tuple[WorkstationEvidence, ...]]:
        return self.journal.workstation_evidence(ids, (self.index, self.view))


@dataclass(frozen=True)
class Fact:
    subject: str
    statement: str
    version: str | None
    domains: tuple[Domain, ...]
    citations: tuple[Citation, ...]
    binding_ids: tuple[str, ...]


@dataclass(frozen=True)
class Section:
    family: Family | None
    domain: Domain | None
    intent: Intent | None
    confidence: float | None
    facts: tuple[Fact, ...]


@dataclass(frozen=True)
class Response:
    status: str
    reason: str
    routed_domains: tuple[Domain, ...]
    sections: tuple[Section, ...] = ()
    model_selections: int = 0


class Selector(Protocol):
    def choose(self, domain: Domain | None, intent: Intent | None,
               facts: tuple[Fact, ...], deadline: float) -> tuple[str, ...]: ...


class _Stop(ValueError):
    pass


def _route_domains(route: RoutePlan) -> tuple[Domain, ...]:
    return tuple(dict.fromkeys(task.domain for task in route.tasks))


@dataclass(frozen=True)
class Router:
    entries: tuple[Entry, ...]
    registry: tuple[Specialist, ...] = DEFAULT_SPECIALISTS
    limits: Limits = Limits()
    _vocabulary: tuple[tuple[Entry, frozenset[str]], ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if (not self.entries or len(self.entries) > 1000
                or len({(entry.binding_id, entry.domain) for entry in self.entries}) != len(self.entries)
                or len({spec.domain for spec in self.registry}) != len(self.registry)):
            raise ValueError("invalid_expert_registry_or_catalog")
        object.__setattr__(self, "_vocabulary", tuple((item, tokens(" ".join(item.terms))) for item in self.entries))

    def _candidates(self, query: str, task: Task | None) -> tuple[tuple[Entry, ...], ...]:
        vocabulary = tokens(query)
        subjects: dict[str, int] = {}
        for entry, words in self._vocabulary:
            if task is not None and (entry.domain is not task.domain or task.intent not in entry.intents):
                continue
            overlap = len(words & vocabulary)
            if overlap:
                subjects[entry.subject] = max(overlap, subjects.get(entry.subject, 0))
        ordered = sorted(subjects, key=lambda subject: (-subjects[subject], subject))
        if ordered:
            peak = subjects[ordered[0]]
            ordered = [subject for subject in ordered if subjects[subject] == peak]
        chosen = ordered[:self.limits.max_subjects]
        if len(ordered) > self.limits.max_subjects:
            raise _Stop("candidate_limit")
        # Include every competing record for a selected subject before any model selection.
        # This includes records registered by another expert.
        return tuple(tuple(entry for entry in self.entries if entry.subject == subject) for subject in chosen)

    def _section(
        self, groups: tuple[tuple[Entry, ...], ...], records: dict[str, WorkstationEvidence],
        task: Task | None, specialist: Specialist | None, version: str | None,
    ) -> Section:
        facts = []
        for group in groups:
            if any(entry.binding_id not in records for entry in group):
                raise _Stop("insufficient_evidence")
            if version is not None:
                group = tuple(entry for entry in group if records[entry.binding_id].version == version)
            if not group:
                continue
            support = tuple(records[key] for key in dict.fromkeys(entry.binding_id for entry in group))
            if len({(item.statement.strip(), item.version) for item in support}) != 1:
                raise _Stop("expert_disagreement")
            relevant = support if specialist is None else tuple(
                row for row in support if row.citation.authority in specialist.authorities and any(
                    entry.binding_id == row.binding_id and entry.domain is specialist.domain
                    and task is not None and task.intent in entry.intents for entry in group
                )
            )
            if not relevant or specialist and len({row.citation.source.series for row in relevant}) < specialist.minimum_sources:
                continue
            first = relevant[0]
            text(first.statement, limit=2048)
            citations = tuple(dict.fromkeys(item.citation for item in relevant))
            ids = tuple(item.binding_id for item in relevant)
            facts.append(Fact(group[0].subject, first.statement, first.version,
                              tuple(sorted({entry.domain for entry in group if entry.binding_id in ids})),
                              citations, ids))
        if not facts:
            raise _Stop("insufficient_evidence")
        return Section(task.family if task else None, task.domain if task else None, task.intent if task else None,
                       task.confidence if task else None, tuple(facts))

    def respond(
        self, request: Request, source: EvidenceSource, *, selector: Selector | None = None, single_agent: bool = False,
    ) -> Response:
        deadline = monotonic() + self.limits.seconds
        route = RoutePlan() if single_agent else plan(request, self.limits.max_tasks)
        domains = _route_domains(route)
        if route.reason:
            return Response("abstain", route.reason, domains)
        tasks: tuple[Task | None, ...] = (None,) if single_agent else route.tasks
        available = {item.domain: item for item in self.registry}
        steps = []
        selections = 0
        try:
            for task in tasks:
                specialist = available.get(task.domain) if task else None
                if task and (specialist is None or task.intent not in specialist.intents
                             or task.confidence < specialist.confidence_floor):
                    raise _Stop("specialist_unqualified")
                groups = self._candidates(task.query if task else request.query, task)
                steps.append((task, specialist, groups))
            ids = tuple(dict.fromkeys(entry.binding_id for _, _, groups in steps for group in groups for entry in group))
            if not ids:
                raise _Stop("insufficient_evidence")
            if len(ids) > self.limits.max_evidence or monotonic() >= deadline:
                raise _Stop("execution_limit")
            with source.open(ids) as snapshot:
                by_id = {row.binding_id: row for row in snapshot}
                sections = tuple(self._section(groups, by_id, task, spec, request.version) for task, spec, groups in steps)
            if selector is not None:
                chosen = []
                for section in sections:
                    if len(section.facts) < 2:
                        chosen.append(section)
                        continue
                    if monotonic() >= deadline:
                        raise _Stop("execution_limit")
                    with source.open(ids) as current:
                        if current != snapshot:
                            raise _Stop("evidence_changed")
                    keys = selector.choose(section.domain, section.intent, section.facts, deadline)
                    indexed = {fact.subject: fact for fact in section.facts}
                    if keys and len(keys) == len(set(keys)) and set(keys) <= indexed.keys():
                        selections += 1
                        order = (*keys, *(subject for subject in indexed if subject not in keys))
                        chosen.append(Section(section.family, section.domain, section.intent, section.confidence,
                                              tuple(indexed[key] for key in order)))
                    else:
                        chosen.append(section)
                sections = tuple(chosen)
            with source.open(ids) as current:
                if current != snapshot:
                    raise _Stop("evidence_changed")
                response = Response("candidate", "reviewed_evidence", domains, sections, selections)
                if monotonic() >= deadline or len(encode(asdict(response))) > self.limits.max_answer_bytes:
                    raise _Stop("execution_limit")
                return response
        except _Stop as exc:
            return Response("abstain", str(exc), domains)
