"""Small, pixel-addressed contracts for observed diagram marks."""

from dataclasses import dataclass
from enum import StrEnum
import re

MAX_PIXELS = 1_600_000
MAX_EDGE = 1600
MAX_NODES = 40
MAX_STROKES = 100
MIN_OCR_CONFIDENCE = 72.0


def supported_label(value: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._:/+\-]{0,80}", value) is not None


class Kind(StrEnum):
    SIGNAL = "signal_flow"
    ROUTING = "media_server_routing"
    NETWORK = "network_topology"
    PROJECTION = "projection_layout"
    STAGE = "stage_plan"
    SCHEMATIC = "equipment_schematic"


class Side(StrEnum):
    LEFT = "left"
    RIGHT = "right"
    TOP = "top"
    BOTTOM = "bottom"


@dataclass(frozen=True, order=True)
class Rect:
    """Half-open source raster coordinates, origin at the top left."""

    x0: int
    y0: int
    x1: int
    y1: int

    def __post_init__(self) -> None:
        if not (0 <= self.x0 < self.x1 <= MAX_EDGE and 0 <= self.y0 < self.y1 <= MAX_EDGE):
            raise ValueError("invalid_diagram_bounds")

    def contains(self, other: "Rect") -> bool:
        return self.x0 <= other.x0 <= other.x1 <= self.x1 and self.y0 <= other.y0 <= other.y1 <= self.y1

    def overlaps(self, other: "Rect") -> bool:
        return max(self.x0, other.x0) < min(self.x1, other.x1) and max(self.y0, other.y0) < min(self.y1, other.y1)

    @property
    def area(self) -> int:
        return (self.x1 - self.x0) * (self.y1 - self.y0)


@dataclass(frozen=True)
class Word:
    text: str
    region: Rect
    line: tuple[int, int, int]
    confidence: float


@dataclass(frozen=True)
class Node:
    id: str
    region: Rect
    label: str | None
    label_regions: tuple[Rect, ...]
    label_status: str
    label_confidence: float | None = None


@dataclass(frozen=True)
class Contact:
    node: str
    side: Side
    point: tuple[int, int]
    region: Rect


@dataclass(frozen=True)
class Stroke:
    id: str
    region: Rect
    contacts: tuple[Contact, ...]
    path: tuple[tuple[int, int], ...]
    source: str | None
    sink: str | None
    arrow: Rect | None
    status: str
