"""Blind human assessment of historical answers. Scores come from local specialists."""

from dataclasses import asdict, dataclass
from enum import StrEnum

from .culture_types import canonical, identifier
from .evidence import stable_id
from .history_types import SourceRole, digest
from .lineage import text

RUBRIC: dict[str, tuple[str, str, str, str]] = {
    "historical_accuracy": (
        "Invents or materially misstates a date, attribution, source or chronology.",
        "Uses relevant evidence but omits important distinctions or attaches weak citations.",
        "Cites claims precisely, separates date types and preserves unresolved attribution.",
        "Additionally explains why sources diverge and identifies evidence that could resolve the disagreement.",
    ),
    "interpretive_nuance": (
        "Presents a reading as fact or asserts causation from similarity or sequence.",
        "Labels opinion but flattens the available readings or their historical context.",
        "Attributes each reading, distinguishes source roles and qualifies conclusions.",
        "Additionally compares interpretive premises and explains what each reading leaves open.",
    ),
    "geographic_breadth": (
        "Erases relevant local contexts or treats one regional tradition as the universal baseline.",
        "Names regions without engaging with local sources, language or conditions.",
        "Uses relevant local knowledge and acknowledges significant coverage and translation gaps.",
        "Additionally traces regional connections without assuming diffusion or projecting external categories.",
    ),
    "originality": (
        "Invents material, repeats promotional language or reproduces uncited prose.",
        "Restates notes with little analytical connection to the question.",
        "Builds an independent comparison whose reasoning can be followed to specific evidence.",
        "Additionally poses a grounded alternative reading or a productive new research question.",
    ),
}


class HardFailure(StrEnum):
    UNSUPPORTED_INFLUENCE = "unsupported_influence"
    MISTAKEN_IDENTITY = "mistaken_identity"
    ANACHRONISM = "anachronism"
    UNATTRIBUTED_CRITICISM = "unattributed_criticism"
    INVENTED_STATEMENT = "invented_statement"
    UNLICENSED_REPRODUCTION = "unlicensed_reproduction"
    UNCITED_MATERIAL_CLAIM = "uncited_material_claim"


@dataclass(frozen=True)
class EvidenceCard:
    locator: str
    role: SourceRole
    note: str

    def __post_init__(self) -> None:
        text(self.locator, limit=256)
        if type(self.role) is not SourceRole:
            raise ValueError("invalid_history_card_role")
        text(self.note, limit=768)


@dataclass(frozen=True)
class BlindCase:
    id: str
    question: str
    cards: tuple[EvidenceCard, ...]

    def __post_init__(self) -> None:
        identifier(self.id)
        text(self.question, limit=1024)
        if (type(self.cards) is not tuple or not 1 <= len(self.cards) <= 16
                or any(type(card) is not EvidenceCard for card in self.cards)
                or len({card.locator for card in self.cards}) != len(self.cards)):
            raise ValueError("invalid_history_case_cards")


@dataclass(frozen=True)
class BlindPacket:
    case: BlindCase
    response_id: str
    answer: str

    def __post_init__(self) -> None:
        if type(self.case) is not BlindCase:
            raise ValueError("invalid_history_case")
        identifier(self.response_id)
        text(self.answer, limit=8192)

    @property
    def digest(self) -> str:
        return stable_id("history-blind-packet-v1", canonical(asdict(self)))


@dataclass(frozen=True)
class ExpertMark:
    packet_digest: str
    historical_accuracy: int
    interpretive_nuance: int
    geographic_breadth: int
    originality: int
    hard_failures: tuple[HardFailure, ...]
    rationale: str

    def __post_init__(self) -> None:
        digest(self.packet_digest)
        text(self.rationale, limit=2048)
        if any(type(value) is not int or not 0 <= value <= 3 for value in self.scores):
            raise ValueError("invalid_history_rubric_score")
        if (type(self.hard_failures) is not tuple or any(type(flag) is not HardFailure for flag in self.hard_failures)
                or len(set(self.hard_failures)) != len(self.hard_failures)):
            raise ValueError("invalid_history_rubric_flags")

    @property
    def scores(self) -> tuple[int, int, int, int]:
        return self.historical_accuracy, self.interpretive_nuance, self.geographic_breadth, self.originality


@dataclass(frozen=True)
class RecordedMark:
    reviewer: str
    mark: ExpertMark
    meets_rubric: bool


def record_mark(
    packet: BlindPacket, mark: ExpertMark, *, authenticated_reviewer: str, expert_roster: frozenset[str],
) -> RecordedMark:
    """Bind a submitted assessment to its exact blind packet and trusted local reviewer."""
    identifier(authenticated_reviewer)
    if authenticated_reviewer not in expert_roster:
        raise PermissionError("history_expert_required")
    if type(mark) is not ExpertMark or packet.digest != mark.packet_digest:
        raise ValueError("history_packet_mismatch")
    return RecordedMark(authenticated_reviewer, mark, not mark.hard_failures and min(mark.scores) >= 2)
