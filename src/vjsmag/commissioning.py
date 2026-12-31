"""Private source-grounded briefs, coverage comparisons and a proposal calendar."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import date
from enum import StrEnum
from typing import Literal

from .culture_types import canonical, day, identifier
from .decision_journal import AuthorizedCitation, Citation, DecisionJournal
from .desk_monitor import (
    ROLE_AUTHORITY, Capture, Conflict, EventDates, MonitorReport, Region, SourceRole, SourceRule, Target, Topic,
    allowlist, check_conflicts, count_groups, digest, disclosures, origin_tokens,
)
from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, RevisionKey, text
from .rights import RightsRequest, RightsScope, Use


class Format(StrEnum):
    INTERVIEW = "interview"
    INVESTIGATION = "technical_investigation"
    REVIEW = "equipment_review"
    CRITICISM = "cultural_criticism"
    TUTORIAL = "tutorial"
    RETROSPECTIVE = "festival_retrospective"


class Audience(StrEnum):
    WORKING_VJS = "working_vjs"
    NEW_PRACTITIONERS = "new_practitioners"
    TECHNICIANS = "av_technicians"
    ARTISTS = "artists"
    CURATORS = "curators"


class DeskRole(StrEnum):
    RESEARCHER = "researcher"
    TECHNICAL_REVIEWER = "technical_reviewer"
    CRITIC = "critic"
    INTERVIEWER = "interviewer"
    FACT_CHECKER = "fact_checker"
    COPY_EDITOR = "copy_editor"


class Kind(StrEnum):
    RELEASE = "release"
    EVENT_DATES = "event_dates"
    BIOGRAPHY = "biography"
    CREDIT = "credit"
    DOCUMENTED_FEATURE = "documented_feature"
    TEST_OUTCOME = "test_outcome"
    RESEARCH_FINDING = "research_finding"
    INTERPRETATION = "interpretation"


_QUALIFYING_ROLES = {
    Kind.RELEASE: frozenset({SourceRole.RELEASE_NOTES}),
    Kind.EVENT_DATES: frozenset({SourceRole.PROGRAMME, SourceRole.MUSEUM}),
    Kind.BIOGRAPHY: frozenset({SourceRole.ARTIST, SourceRole.PROGRAMME, SourceRole.MUSEUM, SourceRole.RESEARCH}),
    Kind.CREDIT: frozenset({SourceRole.ARTIST, SourceRole.PROGRAMME, SourceRole.MUSEUM, SourceRole.RESEARCH}),
    Kind.DOCUMENTED_FEATURE: frozenset({SourceRole.MANUAL, SourceRole.RELEASE_NOTES}),
    Kind.TEST_OUTCOME: frozenset({SourceRole.TEST}),
    Kind.RESEARCH_FINDING: frozenset({SourceRole.RESEARCH}),
    Kind.INTERPRETATION: frozenset({SourceRole.CRITICISM, SourceRole.RESEARCH}),
}
_MIN_ORIGINS = {Kind.BIOGRAPHY: 2, Kind.CREDIT: 2}
_COMMERCIAL_FLAGS = {Conflict.SPONSORSHIP, Conflict.AFFILIATE, Conflict.EQUIPMENT_LOAN, Conflict.UNDISCLOSED}
_QUESTIONS = {
    Kind.RELEASE: "Which dated official release note identifies this exact edition and version?",
    Kind.EVENT_DATES: "What dates does the current primary programme give for this exact edition?",
    Kind.BIOGRAPHY: "Which primary and independent records establish the subject's identity and biography?",
    Kind.CREDIT: "Who performed each role, and which independent records confirm those credits?",
    Kind.DOCUMENTED_FEATURE: "Which manual describes the capability for the exact build and operating conditions?",
    Kind.TEST_OUTCOME: "What has an independent operator reproduced on the stated version and configuration?",
    Kind.RESEARCH_FINDING: "Where does the primary study describe its evidence, method and limitations?",
    Kind.INTERPRETATION: "Who offers this interpretation, and what evidence and alternatives do they address?",
}

_FORMATS = {
    Format.INTERVIEW: (
        "Which creative decisions shaped the work, and how can the artist or crew describe their process?",
        DeskRole.INTERVIEWER, ("How did you decide what the audience would see?", "Which constraints changed the way you worked?"),
    ),
    Format.INVESTIGATION: (
        "What explains the reported technical behavior, and how could a working VJ test it?",
        DeskRole.TECHNICAL_REVIEWER, ("What setup and versions reproduce the symptom?", "What would disprove the proposed cause?"),
    ),
    Format.REVIEW: (
        "Which practical trade-offs matter to a working VJ using this equipment?",
        DeskRole.TECHNICAL_REVIEWER, ("What benchmark separates a practical benefit from a rated specification?",
                                     "Who supplied the equipment, and what conditions accompanied access?"),
    ),
    Format.CRITICISM: (
        "How do documented techniques and local context support different readings of the work?",
        DeskRole.CRITIC, ("Which creative decisions are visible in the evidence?", "What contrary interpretation deserves attention?"),
    ),
    Format.TUTORIAL: (
        "Which versioned steps can a practitioner reproduce, and what should they observe?",
        DeskRole.TECHNICAL_REVIEWER, ("Which builds and prerequisites apply?", "What observation confirms each stage and the recovery?"),
    ),
    Format.RETROSPECTIVE: (
        "How did this particular festival edition develop, and whose work and accounts need attention?",
        DeskRole.RESEARCHER, ("Which programme and corrections establish the edition and venue?",
                               "Which regional voices or contributors are missing from the record?"),
    ),
}


@dataclass(frozen=True)
class Premise:
    id: str
    revision: str
    target: Target
    kind: Kind
    statement: str
    dates: EventDates | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.revision)
        text(self.statement, limit=768)
        if type(self.target) is not Target or type(self.kind) is not Kind:
            raise ValueError("invalid_desk_premise")
        if self.kind is Kind.RELEASE and self.target.topic is not Topic.RELEASE:
            raise ValueError("release_premise_requires_exact_version")
        if self.kind is Kind.EVENT_DATES:
            if type(self.dates) is not EventDates or self.target.topic not in {Topic.FESTIVAL, Topic.EXHIBITION}:
                raise ValueError("event_premise_requires_exact_edition_and_dates")
        elif self.dates is not None:
            raise ValueError("event_dates_outside_event_premise")

    def claim(self, *, supersedes: str | None = None) -> ClaimRevision:
        revision = stable_id("desk-premise-v1", canonical(asdict(self)))
        scope = {
            Kind.CREDIT: ClaimScope.CREDIT, Kind.RELEASE: ClaimScope.TECHNICAL,
            Kind.DOCUMENTED_FEATURE: ClaimScope.TECHNICAL, Kind.TEST_OUTCOME: ClaimScope.TECHNICAL,
        }.get(self.kind, ClaimScope.HISTORY)
        kind = ClaimKind.INTERPRETATION if self.kind is Kind.INTERPRETATION else ClaimKind.FACT
        return ClaimRevision(RevisionKey("desk-premise", self.id, revision), self.statement, kind, scope,
                             limitations=revision, supersedes=supersedes)


@dataclass(frozen=True)
class Proposal:
    id: str
    revision: str
    target: Target
    format: Format
    audience: Audience
    region: Region
    skill: str
    premises: tuple[Premise, ...]
    conflicts: tuple[Conflict, ...] = ()
    proposed_for: date | None = None

    def __post_init__(self) -> None:
        for label in (self.id, self.revision, self.skill):
            identifier(label)
        if (type(self.target) is not Target or type(self.format) is not Format or type(self.audience) is not Audience
                or type(self.region) is not Region):
            raise ValueError("invalid_desk_proposal")
        if (type(self.premises) is not tuple or not 1 <= len(self.premises) <= 6 or any(
            type(item) is not Premise or item.target != self.target for item in self.premises
        ) or len({item.id for item in self.premises}) != len(self.premises)):
            raise ValueError("invalid_desk_proposal_premises")
        if self.format is Format.RETROSPECTIVE and self.target.topic is not Topic.FESTIVAL:
            raise ValueError("retrospective_requires_festival_edition")
        check_conflicts(self.conflicts)
        day(self.proposed_for)

    @property
    def digest(self) -> str:
        return stable_id("desk-proposal-v1", canonical(asdict(self)))


@dataclass(frozen=True)
class SourceProof:
    citation: Citation
    source_role: SourceRole
    publisher: str
    published_on: date | None
    language: str
    derived_from: str | None
    conflicts: tuple[Conflict, ...]


class PremiseStatus(StrEnum):
    FACT = "reviewed_fact"
    ACCOUNT = "attributed_interpretation"
    QUESTION = "open_question"
    DISPUTED = "disputed"


@dataclass(frozen=True)
class Assessment:
    premise_id: str
    kind: Kind
    status: PremiseStatus
    question: str
    statement: str | None
    support: tuple[SourceProof, ...]
    contrary: tuple[SourceProof, ...]
    source_gap: str | None
    event_timing: str | None = None


@dataclass(frozen=True)
class ReviewTask:
    role: DeskRole
    question: str
    premise_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Brief:
    proposal_id: str
    proposal_digest: str
    target: Target
    format: Format
    audience: Audience
    region: Region
    angle: str
    proposed_contributor_role: DeskRole
    proposed_for: date | None
    premises: tuple[Assessment, ...]
    questions: tuple[str, ...]
    uncertainty: tuple[str, ...]
    missing_sources: tuple[str, ...]
    conflicts: tuple[Conflict, ...]
    review_tasks: tuple[ReviewTask, ...]
    status: Literal["proposal_only"] = field(default="proposal_only", init=False)


@dataclass(frozen=True)
class _Source:
    rule: SourceRule
    capture: Capture
    conflicts: tuple[Conflict, ...]

    def proof(self, item: AuthorizedCitation) -> SourceProof:
        assert self.capture.locale is not None
        return SourceProof(item.citation, self.rule.role, item.publisher, item.published_on, self.capture.locale,
                           self.capture.derived_from, self.conflicts)


def _sources(report: MonitorReport, rules: dict[str, SourceRule]) -> dict[RevisionKey, _Source]:
    result = {}
    for capture in report.active:
        key, rule = capture.key, rules.get(capture.source)
        if (key is not None and rule is not None and capture.url == rule.url and capture.observed_at.date() <= report.on
                and rule.valid_on(capture.observed_at.date())
                and (capture.derived_from is None or capture.derived_from in rules)):
            result[key] = _Source(rule, capture, disclosures(capture, rules))
    return result


def _match(premise: Premise, item: AuthorizedCitation, sources: dict[RevisionKey, _Source]) -> _Source | None:
    citation = item.citation
    source = sources.get(citation.source)
    if source is not None:
        rule, capture = source.rule, source.capture
        if (citation.reference == rule.url and citation.snapshot_sha256 == capture.sha256
                and item.publisher == rule.publisher and item.published_on == capture.published_on
                and item.locale == capture.locale and citation.authority in ROLE_AUTHORITY[rule.role]
                and any(note.target == premise.target for note in capture.items)):
            return source
    return None


def _material(
    premise: Premise, citations: tuple[AuthorizedCitation, ...], sources: dict[RevisionKey, _Source],
) -> tuple[tuple[SourceProof, _Source], ...]:
    rows = []
    for item in citations:
        if (source := _match(premise, item, sources)) is not None:
            rows.append((source.proof(item), source))
    return tuple(rows)


def _qualifies(proof: SourceProof, source: _Source, premise: Premise) -> bool:
    if (proof.published_on is None or source.capture.derived_from is not None
            or source.rule.role not in _QUALIFYING_ROLES[premise.kind]):
        return False
    if premise.kind in {Kind.BIOGRAPHY, Kind.CREDIT, Kind.TEST_OUTCOME} and _COMMERCIAL_FLAGS.intersection(proof.conflicts):
        return False
    return premise.dates is None or any(note.target == premise.target and note.dates == premise.dates
                                       for note in source.capture.items)


def _assess(
    premise: Premise, status: str, positive: tuple[AuthorizedCitation, ...], negative: tuple[AuthorizedCitation, ...],
    sources: dict[RevisionKey, _Source], rules: dict[str, SourceRule], on: date,
) -> Assessment:
    support = _material(premise, positive, sources)
    contrary = tuple(proof for proof, _ in _material(premise, negative, sources))
    authority = tuple((proof, source) for proof, source in support if _qualifies(proof, source, premise))
    origins = count_groups(origin_tokens(source.capture, rules) for _, source in authority)
    sufficient = origins >= _MIN_ORIGINS.get(premise.kind, 1)
    if premise.kind in _MIN_ORIGINS:
        sufficient = sufficient and any(proof.source_role in {SourceRole.ARTIST, SourceRole.PROGRAMME, SourceRole.MUSEUM}
                                        for proof, _ in authority)
    question = _QUESTIONS[premise.kind]
    if status in {"conflict", "contradicted"}:
        return Assessment(premise.id, premise.kind, PremiseStatus.DISPUTED, question, None,
                          tuple(proof for proof, _ in support), contrary, "Reconcile the competing accounts.")
    if status != "supported" or not sufficient:
        gap = ("Obtain a dated primary record and dated corroboration from an independent origin." if premise.kind in _MIN_ORIGINS
               else "Obtain a dated, authorized primary reference for the exact premise.")
        return Assessment(premise.id, premise.kind, PremiseStatus.QUESTION, question, None,
                          tuple(proof for proof, _ in support), (), gap)
    timing = None
    if premise.dates is not None:
        timing = "historical" if premise.dates.end < on else "forthcoming" if premise.dates.start > on else "in_progress"
    classification = PremiseStatus.ACCOUNT if premise.kind is Kind.INTERPRETATION else PremiseStatus.FACT
    statement = premise.statement
    if premise.dates is not None:
        statement = (f"The cited source records {premise.dates.start.isoformat()} through "
                     f"{premise.dates.end.isoformat()} for this edition.")
    return Assessment(premise.id, premise.kind, classification, question, statement,
                      tuple(proof for proof, _ in authority), (), None, timing)


def make_brief(
    proposal: Proposal, report: MonitorReport, rules: Iterable[SourceRule], journal: DecisionJournal,
    scope: RightsScope, source_requests: Mapping[RevisionKey, RightsRequest], *, on: date,
) -> Brief:
    """Materialize one proposal using a fresh atomic journal check."""
    day(on)
    if scope.use is not Use.VIEW or on is None or on < report.on:
        raise ValueError("desk_current_private_view_required")
    approved = allowlist(rules, on)
    sources = _sources(report, approved)
    decisions = journal.authorized_claims(tuple(item.claim() for item in proposal.premises), scope, source_requests)
    assessments = tuple(_assess(item, check.status, check.support, check.contradictions, sources, approved, on)
                        for item, check in zip(proposal.premises, decisions, strict=True))
    angle, role, prompts = _FORMATS[proposal.format]
    if proposal.format is Format.RETROSPECTIVE and any(item.event_timing == "forthcoming" for item in assessments):
        angle = "Which sources should the desk retain for a retrospective once this edition takes place?"
    unresolved = tuple(item for item in assessments if item.status in {PremiseStatus.QUESTION, PremiseStatus.DISPUTED})
    missing = tuple(dict.fromkeys(item.source_gap for item in unresolved if item.source_gap is not None))
    questions = tuple(dict.fromkeys((*prompts, *(item.question for item in unresolved))))
    conflicts = set(proposal.conflicts)
    for assessment in assessments:
        for proof in (*assessment.support, *assessment.contrary):
            conflicts.update(proof.conflicts)
    # Disclose interests attached to retained leads even before these sources qualify as evidence.
    for source in sources.values():
        if any(note.target == proposal.target for note in source.capture.items):
            conflicts.update(source.conflicts)
    return Brief(
        proposal.id, proposal.digest, proposal.target, proposal.format, proposal.audience, proposal.region, angle, role, proposal.proposed_for,
        assessments, questions, tuple(item.premise_id for item in unresolved), missing, tuple(sorted(conflicts)),
        (
            ReviewTask(DeskRole.RESEARCHER, "Check local-language originals, regional context and missing voices."),
            ReviewTask(role, prompts[0]),
            ReviewTask(DeskRole.FACT_CHECKER, "Check exact versions, credits, conflicts and contrary evidence.",
                       tuple(item.premise_id for item in assessments)),
            ReviewTask(DeskRole.COPY_EDITOR, "Check that questions, attributed interpretations and facts remain distinct."),
        ),
    )


@dataclass(frozen=True)
class CoverageItem:
    """Permissioned planning or prior coverage metadata supplied by the editor."""

    target: Target
    region: Region
    role: DeskRole
    skill: str
    covered_on: date

    def __post_init__(self) -> None:
        day(self.covered_on)
        identifier(self.skill)
        if (self.covered_on is None or type(self.target) is not Target or type(self.region) is not Region
                or type(self.role) is not DeskRole):
            raise ValueError("invalid_desk_coverage")


@dataclass(frozen=True)
class Coverage:
    by_region: tuple[tuple[Region, int], ...]
    uncovered_regions: tuple[Region, ...]
    recent_items: int


@dataclass(frozen=True)
class RankedPitch:
    target: Target
    format: Format
    proposals: tuple[str, ...]
    regional_count: int
    topical_count: int
    role_count: int
    skill_count: int
    exact_target_count: int


def compare_coverage(
    proposals: Iterable[Proposal], prior: Iterable[CoverageItem], *, on: date, recent_days: int = 180,
) -> tuple[Coverage, tuple[RankedPitch, ...]]:
    day(on)
    if on is None or type(recent_days) is not int or not 1 <= recent_days <= 3650:
        raise ValueError("invalid_desk_coverage_window")
    cutoff = date.fromordinal(max(1, on.toordinal() - recent_days + 1))
    recent = {row for row in prior if cutoff <= row.covered_on <= on}
    regions = Counter(row.region for row in recent)
    topics = Counter(row.target.topic for row in recent)
    roles = Counter(row.role for row in recent)
    skills = Counter(row.skill for row in recent)
    targets = Counter(row.target for row in recent)
    counts = tuple((region, regions[region]) for region in Region)
    measured = {Region.AFRICA, Region.ASIA, Region.EUROPE, Region.LATIN_AMERICA_CARIBBEAN, Region.NORTH_AMERICA, Region.OCEANIA}
    coverage = Coverage(counts, tuple(region for region, count in counts if region in measured and not count), len(recent))
    groups: dict[tuple[Target, Format], list[Proposal]] = {}
    proposal_ids = set()
    for item in proposals:
        if item.id in proposal_ids:
            raise ValueError("duplicate_desk_proposal_id")
        proposal_ids.add(item.id)
        groups.setdefault((item.target, item.format), []).append(item)
    ranked = []
    for (target, form), group in groups.items():
        labels = {item.region for item in group}
        count = regions[next(iter(labels))] if len(labels) == 1 and labels <= measured else len(recent)
        skill = {item.skill for item in group}
        ranked.append(RankedPitch(target, form, tuple(sorted(item.id for item in group)), count, topics[target.topic],
                                  roles[_FORMATS[form][1]], max(skills[label] for label in skill), targets[target]))
    return coverage, tuple(sorted(ranked, key=lambda row: (row.exact_target_count, row.regional_count, row.topical_count,
                                                           row.role_count, row.skill_count, row.target, row.format)))


class SlotState(StrEnum):
    PROPOSED = "proposed"
    RESERVE = "reserve"


@dataclass(frozen=True)
class CalendarSlot:
    id: str
    proposal_id: str
    proposal_digest: str
    proposed_for: date
    state: SlotState
    contributor_role: DeskRole

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.proposal_id)
        digest(self.proposal_digest)
        day(self.proposed_for)
        if self.proposed_for is None or type(self.state) is not SlotState or type(self.contributor_role) is not DeskRole:
            raise ValueError("desk_calendar_requires_proposal_or_reserve")


@dataclass(frozen=True)
class CalendarChange:
    slot: str
    kind: str
    before: CalendarSlot | None
    after: CalendarSlot | None


def review_calendar(proposals: Iterable[Proposal], slots: Iterable[CalendarSlot]) -> tuple[CalendarSlot, ...]:
    pool = {}
    for item in proposals:
        if item.id in pool:
            raise ValueError("duplicate_desk_proposal_id")
        pool[item.id] = item
    result = tuple(slots)
    if len({slot.id for slot in result}) != len(result):
        raise ValueError("duplicate_desk_calendar_slot")
    for slot in result:
        proposal = pool.get(slot.proposal_id)
        if proposal is None or slot.proposal_digest != proposal.digest or slot.contributor_role is not _FORMATS[proposal.format][1]:
            raise ValueError("desk_calendar_proposal_binding_mismatch")
    return tuple(sorted(result, key=lambda slot: (slot.proposed_for, slot.id)))


def calendar_diff(previous: Iterable[CalendarSlot], current: Iterable[CalendarSlot]) -> tuple[CalendarChange, ...]:
    def indexed(items: Iterable[CalendarSlot]) -> dict[str, CalendarSlot]:
        rows = tuple(items)
        result = {slot.id: slot for slot in rows}
        if len(result) != len(rows):
            raise ValueError("duplicate_desk_calendar_slot")
        return result

    before, after = indexed(previous), indexed(current)
    return tuple(CalendarChange(key, "added" if key not in before else "removed" if key not in after else "proposed_change",
                                before.get(key), after.get(key))
                 for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key))


def render_brief(brief: Brief) -> str:
    """Plain-text handout for the local editorial review."""
    lines = [
        f"{brief.format.value.replace('_', ' ').title()} · proposal {brief.proposal_id}",
        f"Audience — {brief.audience.value.replace('_', ' ')}",
        f"Region — {brief.region.value.replace('_', ' ')}",
        f"Angle — {brief.angle}",
        f"Proposed contributor role — {brief.proposed_contributor_role.value.replace('_', ' ')}",
        f"Proposed review date — {brief.proposed_for or 'open'}",
        "",
    ]
    for row in brief.premises:
        lines.append(f"[{row.status.value}] {row.statement or row.question}")
        if row.event_timing:
            lines.append(f"  Event timing — {row.event_timing}")
        support_label = "Reviewed reference for follow-up" if row.source_gap else "Evidence"
        for label, sources in ((support_label, row.support), ("Contrary account", row.contrary)):
            for proof in sources:
                locator = proof.citation.locator
                page = f", page {locator.page}" if locator.page is not None else ""
                lines.append(f"  {label} — {proof.publisher}, {proof.published_on or 'undated'}, "
                             f"{proof.citation.source.revision}, {locator.anchor}{page}, {proof.citation.reference}")
    lines.append("")
    lines.extend(f"Question — {question}" for question in brief.questions)
    lines.extend(f"Reporting gap — {gap}" for gap in brief.missing_sources)
    lines.extend(f"Potential conflict — {value.value.replace('_', ' ')}" for value in brief.conflicts)
    return "\n".join(lines) + "\n"
