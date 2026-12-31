"""Offline replay of allowlisted editorial source observations."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from itertools import islice
import re
from urllib.parse import urlsplit

from .culture_types import day, identifier, language, lookup_key, web_url
from .lineage import RevisionKey, SourceKind, text

MAX_CAPTURES = 4096


class Topic(StrEnum):
    ARTIST = "artist"
    BREAKTHROUGH = "technical_breakthrough"
    FESTIVAL = "festival"
    RELEASE = "software_release"
    CREATIVE_CODING = "creative_coding_movement"
    EXHIBITION = "av_exhibition"
    RESEARCH = "research"


class Region(StrEnum):
    AFRICA = "africa"
    ASIA = "asia"
    EUROPE = "europe"
    LATIN_AMERICA_CARIBBEAN = "latin_america_caribbean"
    NORTH_AMERICA = "north_america"
    OCEANIA = "oceania"
    TRANSREGIONAL = "transregional"
    UNKNOWN = "unknown"


class SourceRole(StrEnum):
    MANUAL = "official_manual"
    RELEASE_NOTES = "official_release_notes"
    ARTIST = "artist_site"
    PROGRAMME = "official_programme"
    MUSEUM = "museum_catalogue"
    FEED = "public_feed"
    RESEARCH = "academic_research"
    TEST = "independent_test"
    CRITICISM = "criticism"
    PRESS = "press_release"


ROLE_AUTHORITY = {
    SourceRole.MANUAL: frozenset({SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.STANDARD}),
    SourceRole.RELEASE_NOTES: frozenset({SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.MANUFACTURER}),
    SourceRole.ARTIST: frozenset({SourceKind.ARTIST}),
    SourceRole.PROGRAMME: frozenset({SourceKind.EVENT}),
    SourceRole.MUSEUM: frozenset({SourceKind.EVENT, SourceKind.OFFICIAL_DOCUMENTATION}),
    SourceRole.FEED: frozenset({SourceKind.EVENT, SourceKind.SPECIALIST, SourceKind.OFFICIAL_DOCUMENTATION}),
    SourceRole.RESEARCH: frozenset({SourceKind.ACADEMIC}),
    SourceRole.TEST: frozenset({SourceKind.REPRODUCED_TEST}),
    SourceRole.CRITICISM: frozenset({SourceKind.SPECIALIST, SourceKind.ACADEMIC}),
    SourceRole.PRESS: frozenset({SourceKind.MANUFACTURER, SourceKind.EVENT, SourceKind.OFFICIAL_DOCUMENTATION}),
}


class Conflict(StrEnum):
    SPONSORSHIP = "sponsorship"
    AFFILIATE = "affiliate"
    EQUIPMENT_LOAN = "equipment_loan"
    ORGANIZER = "organizer"
    VENDOR = "vendor"
    UNDISCLOSED = "undisclosed_relationship"


def digest(value: str) -> None:
    if type(value) is not str or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("invalid_desk_digest")


def instant(value: datetime) -> None:
    if type(value) is not datetime or value.utcoffset() != timedelta(0):
        raise ValueError("desk_utc_timestamp_required")


@dataclass(frozen=True)
class SourceRule:
    id: str
    url: str
    publisher: str
    origin: str
    role: SourceRole
    access_terms: str
    valid_from: date
    expires_on: date | None = None
    conflicts: tuple[Conflict, ...] = ()

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.origin)
        web_url(self.url)
        parsed = urlsplit(self.url)
        if parsed.scheme != "https" or parsed.query or parsed.fragment:
            raise ValueError("desk_exact_https_reference_required")
        text(self.publisher, limit=256)
        text(self.access_terms, limit=512)
        day(self.valid_from)
        day(self.expires_on)
        if (self.valid_from is None or self.expires_on is not None and self.expires_on < self.valid_from
                or type(self.role) is not SourceRole):
            raise ValueError("invalid_desk_source_rule")
        check_conflicts(self.conflicts)

    def valid_on(self, on: date) -> bool:
        return self.valid_from <= on and (self.expires_on is None or on <= self.expires_on)


def check_conflicts(values: tuple[Conflict, ...]) -> None:
    if (type(values) is not tuple or any(type(value) is not Conflict for value in values)
            or len(values) != len(set(values))):
        raise ValueError("invalid_desk_conflicts")


@dataclass(frozen=True, order=True)
class Target:
    topic: Topic
    subject: str
    edition: str = ""
    version: str = ""

    def __post_init__(self) -> None:
        identifier(self.subject)
        if type(self.topic) is not Topic:
            raise ValueError("invalid_desk_topic")
        if self.edition:
            identifier(self.edition)
        if (type(self.edition) is not str or type(self.version) is not str
                or self.version and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,95}", self.version)):
            raise ValueError("invalid_desk_target")
        if self.topic in {Topic.FESTIVAL, Topic.EXHIBITION, Topic.RELEASE} and not self.edition:
            raise ValueError("desk_edition_required")
        if self.topic is Topic.RELEASE and not self.version:
            raise ValueError("desk_exact_release_required")
        if self.version.casefold() in {"latest", "current", "unknown", "tbd"}:
            raise ValueError("desk_exact_release_required")


@dataclass(frozen=True)
class EventDates:
    start: date
    end: date

    def __post_init__(self) -> None:
        day(self.start)
        day(self.end)
        if self.start is None or self.end is None or self.start > self.end:
            raise ValueError("invalid_desk_event_dates")


@dataclass(frozen=True)
class Item:
    id: str
    target: Target
    summary: str
    region: Region
    dates: EventDates | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        text(self.summary, limit=768)
        if type(self.target) is not Target or type(self.region) is not Region:
            raise ValueError("invalid_desk_item")
        if self.dates is not None and (type(self.dates) is not EventDates
                                       or self.target.topic not in {Topic.FESTIVAL, Topic.EXHIBITION}):
            raise ValueError("dates_require_desk_event")


class CaptureStatus(StrEnum):
    AVAILABLE = "available"
    WITHDRAWN = "withdrawn"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class Capture:
    source: str
    url: str
    observed_at: datetime
    status: CaptureStatus
    revision: str | None = None
    sha256: str | None = None
    published_on: date | None = None
    locale: str | None = None
    items: tuple[Item, ...] = ()
    derived_from: str | None = None
    conflicts: tuple[Conflict, ...] = ()

    def __post_init__(self) -> None:
        identifier(self.source)
        web_url(self.url)
        instant(self.observed_at)
        if type(self.status) is not CaptureStatus or type(self.items) is not tuple or len(self.items) > 128:
            raise ValueError("invalid_desk_capture")
        check_conflicts(self.conflicts)
        if self.status is CaptureStatus.AVAILABLE:
            if self.revision is None or self.sha256 is None or self.locale is None:
                raise ValueError("desk_document_revision_digest_and_language_required")
            identifier(self.revision)
            digest(self.sha256)
            language(self.locale)
            day(self.published_on)
            if self.published_on is not None and self.published_on > self.observed_at.date():
                raise ValueError("desk_publication_cannot_postdate_capture")
            if self.derived_from is not None:
                identifier(self.derived_from)
                if self.derived_from == self.source:
                    raise ValueError("invalid_desk_origin")
            if any(type(item) is not Item for item in self.items) or len({item.id for item in self.items}) != len(self.items):
                raise ValueError("duplicate_or_invalid_desk_item")
        elif any(value is not None for value in (self.revision, self.sha256, self.published_on, self.locale, self.derived_from)
                 ) or self.items or self.conflicts:
            raise ValueError("desk_status_capture_cannot_carry_document")

    @property
    def key(self) -> RevisionKey | None:
        return RevisionKey("desk-source", self.source, self.revision) if self.revision is not None else None


class ChangeKind(StrEnum):
    NEW = "new"
    REVISED = "revised"
    SOURCE_REVISION = "source_revision"
    RESCHEDULED = "rescheduled"
    REMOVED_ITEM = "removed_item"
    WITHDRAWN = "withdrawn"
    RESTORED = "restored"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class GuidePin:
    guide: str
    release: Target

    def __post_init__(self) -> None:
        identifier(self.guide)
        if type(self.release) is not Target or self.release.topic is not Topic.RELEASE:
            raise ValueError("desk_guide_requires_exact_release")


@dataclass(frozen=True)
class Change:
    source: str
    kind: ChangeKind
    before: Item | None
    after: Item | None
    previous_revision: str | None
    current_revision: str | None
    guides_for_review: tuple[str, ...] = ()


@dataclass(frozen=True)
class Lead:
    target: Target
    changes: tuple[Change, ...]
    sources: tuple[str, ...]
    document_groups: int
    regional_labels: tuple[Region, ...]
    timing: str
    urgency: str
    follow_up: str
    conflicts: tuple[Conflict, ...]


@dataclass(frozen=True)
class MonitorReport:
    on: date
    history: tuple[Capture, ...]
    active: tuple[Capture, ...]
    changes: tuple[Change, ...]
    leads: tuple[Lead, ...]
    excluded: int


def allowlist(rules: Iterable[SourceRule], on: date) -> dict[str, SourceRule]:
    day(on)
    items = tuple(islice(rules, MAX_CAPTURES + 1))
    if (on is None or len(items) > MAX_CAPTURES or len({rule.id for rule in items}) != len(items)
            or len({rule.url for rule in items}) != len(items)):
        raise ValueError("invalid_desk_allowlist")
    return {rule.id: rule for rule in items if rule.valid_on(on)}


def _permitted(item: Capture, rules: dict[str, SourceRule]) -> bool:
    rule = rules.get(item.source)
    return (rule is not None and rule.url == item.url and rule.valid_on(item.observed_at.date())
            and (item.derived_from is None or item.derived_from in rules))


def _doc(item: Capture) -> Capture:
    return Capture(item.source, item.url, item.observed_at, item.status, item.revision, item.sha256, item.published_on,
                   item.locale, tuple(sorted(item.items, key=lambda row: row.id)), item.derived_from, tuple(sorted(item.conflicts)))


def _identity(item: Capture) -> tuple:
    return item.sha256, item.published_on, item.locale, item.items, item.derived_from, item.conflicts


def _events(
    before: Capture | None, incoming: Capture, restored: bool, guides: tuple[GuidePin, ...],
) -> tuple[Change, ...]:
    revision = before.revision if before else None
    if incoming.status in {CaptureStatus.RATE_LIMITED, CaptureStatus.UNAVAILABLE}:
        kind = ChangeKind.RATE_LIMITED if incoming.status is CaptureStatus.RATE_LIMITED else ChangeKind.UNAVAILABLE
        return (Change(incoming.source, kind, None, None, revision, None),)
    previous = {item.id: item for item in before.items} if before else {}
    current = {item.id: item for item in incoming.items}
    records = []
    for key in sorted(previous.keys() | current.keys()):
        old, new = previous.get(key), current.get(key)
        if incoming.status is CaptureStatus.WITHDRAWN:
            kind = ChangeKind.WITHDRAWN
        elif restored:
            kind = ChangeKind.RESTORED
        elif old is None:
            kind = ChangeKind.NEW
        elif new is None:
            kind = ChangeKind.REMOVED_ITEM
        elif old.target != new.target:
            raise ValueError("desk_item_key_reused_for_another_target")
        elif old.dates != new.dates and old.dates is not None and new.dates is not None:
            kind = ChangeKind.RESCHEDULED
        elif old != new or (
            before is not None and new.target.topic is Topic.RELEASE
            and (before.sha256, before.published_on, before.locale) != (incoming.sha256, incoming.published_on, incoming.locale)
        ):
            kind = ChangeKind.REVISED
        else:
            continue
        affected = {item.target for item in (old, new) if item is not None}
        pins = tuple(sorted({pin.guide for pin in guides if pin.release in affected}))
        records.append(Change(incoming.source, kind, old, new, revision, incoming.revision, pins))
    if not records and incoming.status is CaptureStatus.WITHDRAWN:
        records.append(Change(incoming.source, ChangeKind.WITHDRAWN, None, None, revision, None))
    elif not records and before is not None and _identity(before) != _identity(incoming):
        records.append(Change(incoming.source, ChangeKind.SOURCE_REVISION, None, None, revision, incoming.revision))
    return tuple(records)


def origin_tokens(capture: Capture, rules: dict[str, SourceRule]) -> tuple[str, ...]:
    rule = rules[capture.source]
    tokens = {f"origin:{rule.origin}", f"publisher:{lookup_key(rule.publisher)}"}
    if capture.derived_from is not None:
        tokens.add(f"origin:{rules[capture.derived_from].origin}")
    if capture.sha256 is not None:
        tokens.add(f"digest:{capture.sha256}")
    return tuple(sorted(tokens))


def disclosures(capture: Capture, rules: dict[str, SourceRule]) -> tuple[Conflict, ...]:
    flags = set(capture.conflicts) | set(rules[capture.source].conflicts)
    if capture.derived_from is not None:
        flags.update(rules[capture.derived_from].conflicts)
    return tuple(sorted(flags))


def count_groups(keys: Iterable[tuple[str, ...]]) -> int:
    """Group known origins and identical documents transitively."""
    groups: list[set[str]] = []
    for row in keys:
        tokens = set(row)
        related = [group for group in groups if group & tokens]
        groups = [group for group in groups if group not in related]
        groups.append(tokens.union(*related))
    return len(groups)


def _repeat(
    change: Change, active_before: tuple[Capture, ...], active: dict[str, Capture], rules: dict[str, SourceRule],
) -> bool:
    item = change.after
    current = active.get(change.source)
    if change.kind is not ChangeKind.NEW or item is None or current is None:
        return False
    tokens = set(origin_tokens(current, rules))
    return any(
        before.source != current.source and tokens.intersection(origin_tokens(before, rules))
        and (before.sha256 == current.sha256 or current.derived_from is not None
             or before.derived_from is not None and before.derived_from == current.source)
        and any(note.target == item.target and note.dates == item.dates for note in before.items)
        for before in active_before
    )


def _queue(
    changes: tuple[Change, ...], active_before: tuple[Capture, ...], active: tuple[Capture, ...],
    rules: dict[str, SourceRule], on: date,
) -> tuple[Lead, ...]:
    groups: dict[Target, list[Change]] = {}
    current = {item.source: item for item in active}
    for change in changes:
        item = change.after or change.before
        if item is not None and not _repeat(change, active_before, current, rules):
            groups.setdefault(item.target, []).append(change)
    leads = []
    for target, records in groups.items():
        captures = tuple(cap for cap in active if any(item.target == target for item in cap.items))
        windows = {item.dates for cap in captures for item in cap.items if item.target == target and item.dates is not None}
        timing = "date_disputed" if len(windows) > 1 else "undated"
        if len(windows) == 1:
            window = next(iter(windows))
            assert window is not None
            timing = "historical" if window.end < on else "reported_future" if window.start > on else "reported_in_progress"
        sources = set(row.source for row in records) | {cap.source for cap in captures}
        regions = {item.region for row in records for item in (row.before, row.after) if item is not None}
        regions.update(item.region for cap in captures for item in cap.items if item.target == target)
        conflicts = {flag for source in sources for flag in rules[source].conflicts}
        conflicts.update(flag for cap in captures for flag in disclosures(cap, rules))
        correction = any(row.kind in {ChangeKind.WITHDRAWN, ChangeKind.REMOVED_ITEM, ChangeKind.RESCHEDULED} for row in records)
        urgency = "review_correction" if correction else "review_proposal"
        follow_up = ("Reconcile the dated source revisions and flag any dependent material." if correction else
                     "Find an exact dated primary reference and an independent account before commissioning.")
        leads.append(Lead(target, tuple(records), tuple(sorted(sources)),
                          count_groups(origin_tokens(cap, rules) for cap in captures), tuple(sorted(regions)), timing,
                          urgency, follow_up, tuple(sorted(conflicts))))
    return tuple(sorted(leads, key=lambda item: (item.urgency, item.target)))


def replay(
    previous: Iterable[Capture], incoming: Iterable[Capture], rules: Iterable[SourceRule], *,
    now: datetime, guides: tuple[GuidePin, ...] = (),
) -> MonitorReport:
    """Append one manual observation per source and keep the last revision through access failures."""
    instant(now)
    approved = allowlist(rules, now.date())
    old = tuple(islice(previous, MAX_CAPTURES + 1))
    new = tuple(islice(incoming, MAX_CAPTURES + 1))
    if len(old) + len(new) > MAX_CAPTURES:
        raise ValueError("desk_capture_limit")
    permitted = tuple(_doc(row) for row in new if _permitted(row, approved))
    if len({item.source for item in permitted}) != len(permitted):
        raise ValueError("desk_one_observation_per_source_per_batch")
    history = [_doc(row) for row in old if _permitted(row, approved)]
    by_source: dict[str, Capture] = {}
    last_document: dict[str, Capture] = {}
    revisions: dict[RevisionKey, Capture] = {}
    subjects: dict[tuple[str, str], Target] = {}
    withdrawn: set[str] = set()

    def apply(item: Capture) -> None:
        prior = by_source.get(item.source)
        if item.observed_at > now or prior is not None and item.observed_at <= prior.observed_at:
            raise ValueError("desk_capture_clock_or_order")
        if item.status is CaptureStatus.AVAILABLE and (key := item.key) is not None:
            if key in revisions and _identity(revisions[key]) != _identity(item):
                raise ValueError("desk_source_revision_reused")
            # Going back to a replaced revision requires a new revision and review, even when bytes match.
            if key in revisions and item.source in last_document and last_document[item.source].key != key:
                raise ValueError("desk_source_revision_rollback")
            for note in item.items:
                subject = subjects.setdefault((item.source, note.id), note.target)
                if subject != note.target:
                    raise ValueError("desk_item_key_reused_for_another_target")
            revisions[key] = item
            last_document[item.source] = item
            withdrawn.discard(item.source)
        elif item.status is CaptureStatus.WITHDRAWN:
            withdrawn.add(item.source)
        by_source[item.source] = item

    for item in sorted(history, key=lambda row: (row.observed_at, row.source)):
        apply(item)
    active_before = tuple(last_document[key] for key in sorted(last_document.keys() - withdrawn))
    changes: list[Change] = []
    for item in sorted(permitted, key=lambda row: (row.observed_at, row.source)):
        restored = item.source in withdrawn and item.status is CaptureStatus.AVAILABLE
        before = None if item.source in withdrawn and not restored else last_document.get(item.source)
        prior = by_source.get(item.source)
        apply(item)
        history.append(item)
        if prior is None or prior.status is not item.status or item.status is CaptureStatus.AVAILABLE:
            changes.extend(_events(before, item, restored, guides))
    # Rate-limit and other observations remain in history without turning an earlier document into a withdrawal.
    active = tuple(last_document[key] for key in sorted(last_document.keys() - withdrawn))
    notices = tuple(changes)
    return MonitorReport(now.date(), tuple(sorted(history, key=lambda row: (row.observed_at, row.source))), active,
                         notices, _queue(notices, active_before, active, approved, now.date()), len(new) - len(permitted))
