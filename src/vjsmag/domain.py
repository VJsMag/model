"""Deterministic VJ domain contracts; no inferred compatibility or identity."""
from dataclasses import dataclass
from datetime import date
from fractions import Fraction


def story_type(fields: dict) -> str:
    if fields.get("event_dates"):
        return "event"
    if fields.get("retrospective_written") and fields.get("archive_date_label"):
        return "retrospective"
    for kind in ("news", "spotlight", "guide"):
        if fields.get(kind) is True:
            return kind
    return "feature"


@dataclass(frozen=True)
class Release:
    product: str
    edition: str
    version: str
    platform: str
    source_locator: str
    documented: bool
    tested: bool = False


def version_key(version: str) -> tuple[int, ...]:
    parts = version.split(".")
    if not parts or any(not p.isascii() or not p.isdecimal() for p in parts):
        raise ValueError("unknown_version_format")
    return tuple(map(int,parts))


@dataclass(frozen=True)
class Port:
    """Legacy field-comparison input. Use signal_types.Port for reviewed rig analysis."""

    direction: str
    protocol: str | None
    revision: str | None
    connector: str | None
    frame_rate: Fraction | None
    evidence_locator: str | None


def signal_status(source: Port, sink: Port) -> tuple[str,str]:
    """Compare legacy fields. A documented_match here is a candidate for rig review."""
    if source.direction != "out" or sink.direction != "in":
        return "incompatible","direction"
    if any(v is None or v=="" for p in (source,sink)
           for v in (p.protocol,p.revision,p.connector,p.frame_rate,p.evidence_locator)):
        return "insufficient_evidence","missing_specification"
    for attr in ("protocol","revision","connector","frame_rate"):
        if getattr(source,attr) != getattr(sink,attr):
            return "requires_review", f"different_{attr}"
    return "documented_match","specified_fields_only_not_measured"


@dataclass(frozen=True)
class Credit:
    performer_id: str
    event_edition: str
    role: str
    locator: str
    reviewed: bool


def credits_for(credits: tuple[Credit,...], edition: str) -> tuple[Credit,...]:
    return tuple(c for c in credits if c.event_edition==edition and c.reviewed and c.locator.strip())


@dataclass(frozen=True)
class Guide:
    release: Release
    verified_at: date | None
    review_by: date | None
    test_status: str
    rollback: str


def guide_status(guide: Guide, now: date, requested_version: str) -> str:
    if guide.release.version != requested_version:
        return "historical"
    if not guide.verified_at or not guide.review_by or not guide.rollback or guide.review_by<=now:
        return "review_required"
    if guide.test_status!="executed" or not guide.release.tested:
        return "not_executed"
    return "tested_for_version"


@dataclass(frozen=True)
class Segment:
    start_ms: int
    end_ms: int
    text: str
    kind: str


def segments_valid(segments: tuple[Segment,...], duration_ms: int) -> bool:
    previous = 0
    for s in segments:
        if not (previous<=s.start_ms<s.end_ms<=duration_ms) or s.kind not in {"speech","silence","non_speech"}:
            return False
        if s.kind!="speech" and s.text:
            return False
        previous=s.end_ms
    return duration_ms>=0
