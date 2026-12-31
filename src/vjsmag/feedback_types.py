"""Constrained feedback, applicability and replay contracts."""

from dataclasses import dataclass
from enum import StrEnum
import re
import unicodedata

from .lineage import text
from .retrieval import normalize
from .workstation_files import digest_value


def words(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", normalize(value), re.UNICODE))


def exact_query(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold()


def matches(phrase: str, value: str) -> bool:
    return f" {words(phrase)} " in f" {words(value)} "


def code(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value) is None:
        raise ValueError("invalid_feedback_code")


class Kind(StrEnum):
    CORRECTION = "correction"
    TERM = "terminology"
    CONVENTION = "convention"
    PROCEDURE = "procedure"
    ROUTE = "route"
    TOOL = "tool"


class Origin(StrEnum):
    HUMAN = "human"
    MODEL = "model"


class Verdict(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    DISPUTED = "unresolved_disagreement"
    OUTDATED = "outdated_evidence"


class Domain(StrEnum):
    AV = "av_engineering"
    PROJECTION = "projection_mapping"
    FILM = "filmmaking"
    HISTORY = "art_history"
    JOURNALISM = "journalism"
    CODE = "creative_coding"
    VJ = "vj"


class Tool(StrEnum):
    LOOKUP = "lookup"
    QUOTE = "literal_quote"
    FRAME_DELAY = "frame_delay"
    PROCEDURE = "verified_procedure"


TOOLS = {
    Domain.AV: frozenset({Tool.FRAME_DELAY, Tool.PROCEDURE}),
    Domain.FILM: frozenset({Tool.FRAME_DELAY, Tool.PROCEDURE}),
    Domain.JOURNALISM: frozenset({Tool.QUOTE}),
    Domain.HISTORY: frozenset({Tool.QUOTE}),
    Domain.PROJECTION: frozenset({Tool.PROCEDURE}),
    Domain.CODE: frozenset(),
    Domain.VJ: frozenset({Tool.PROCEDURE}),
}


@dataclass(frozen=True)
class Rule:
    kind: Kind
    trigger: str
    value: str
    version: str | None = None

    def __post_init__(self) -> None:
        if type(self.kind) is not Kind:
            raise ValueError("invalid_feedback_kind")
        text(self.trigger, limit=120)
        text(self.value, limit=256)
        if not words(self.trigger):
            raise ValueError("invalid_rule_trigger")
        if self.version is not None:
            text(self.version, limit=64)
        if self.kind in (Kind.CORRECTION, Kind.PROCEDURE):
            digest_value(self.value)
            if self.version is None and self.kind is Kind.PROCEDURE:
                raise ValueError("procedure_version_required")
        elif self.kind is Kind.ROUTE:
            Domain(self.value)
        elif self.kind is Kind.TOOL:
            if Tool(self.value) not in (Tool.QUOTE, Tool.FRAME_DELAY):
                raise ValueError("invalid_tool_override")
        elif not words(self.value) or self.value == self.trigger:
            raise ValueError("invalid_replacement")

    @property
    def binding(self) -> str | None:
        return self.value if self.kind in (Kind.CORRECTION, Kind.PROCEDURE) else None

    def applies(self, query: str, version: str | None) -> bool:
        if self.version not in (None, version):
            return False
        if self.kind in (Kind.CORRECTION, Kind.PROCEDURE):
            return self.version == version and exact_query(self.trigger) == exact_query(query)
        return matches(self.trigger, query)


@dataclass(frozen=True)
class Task:
    query: str
    version: str | None = None
    candidate: str | None = None
    frames: int | None = None
    fps_numerator: int | None = None
    fps_denominator: int | None = None

    def __post_init__(self) -> None:
        text(self.query, limit=512)
        if not words(self.query):
            raise ValueError("empty_task_terms")
        if self.version is not None:
            text(self.version, limit=64)
        if self.candidate is not None:
            text(self.candidate, limit=2000)
        timing = (self.frames, self.fps_numerator, self.fps_denominator)
        if timing != (None, None, None) and any(
            type(value) is not int or not low <= value <= high for value, (low, high) in
            zip(timing, ((0, 100000), (1, 120000), (1, 1001)), strict=True)
        ):
            raise ValueError("invalid_frame_budget")


class ObservationKind(StrEnum):
    ERROR = "recurring_error"
    GAP = "knowledge_gap"


@dataclass(frozen=True)
class Observation:
    event: str
    case: str
    pattern: str
    kind: ObservationKind

    def __post_init__(self) -> None:
        for value in (self.event, self.case):
            digest_value(value)
        code(self.pattern)
        if type(self.kind) is not ObservationKind:
            raise ValueError("invalid_observation_kind")


@dataclass(frozen=True)
class Outcome:
    status: str
    domain: Domain | None = None
    tool: Tool | None = None
    binding: str | None = None
    evidence_id: str | None = None
    answer: str | None = None
    violations: tuple[str, ...] = ()
    preferences: tuple[str, ...] = ()
