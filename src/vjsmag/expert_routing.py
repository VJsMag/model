"""Bounded hierarchical classification for the application expert registry."""

from dataclasses import dataclass
from enum import StrEnum
import re

from .lineage import text
from .retrieval import normalize


class Domain(StrEnum):
    VJ = "vj"
    AV = "av_engineering"
    PROJECTION = "projection_mapping"
    FILM = "filmmaking"
    CODE = "creative_coding"
    HISTORY = "art_history"
    JOURNALISM = "journalism"


class Family(StrEnum):
    LIVE = "live_systems"
    CREATIVE = "creative_production"
    EDITORIAL = "editorial_research"


class Intent(StrEnum):
    EXPLAIN = "explain"
    DIAGNOSE = "diagnose"
    ESTIMATE = "estimate"
    PLAN = "plan"
    VERIFY = "verify"


FAMILIES = {
    Domain.VJ: Family.LIVE, Domain.AV: Family.LIVE, Domain.PROJECTION: Family.LIVE,
    Domain.FILM: Family.CREATIVE, Domain.CODE: Family.CREATIVE,
    Domain.HISTORY: Family.EDITORIAL, Domain.JOURNALISM: Family.EDITORIAL,
}

SIGNALS = {
    Domain.VJ: ("vj set", "vj", "clip layer", "beat grid", "rehearsal cue", "visual deck", "resolume", "vdmx", "cue handoff"),
    Domain.AV: ("signal path", "genlock", "timecode", "ndi feed", "hdmi", "sdi", "led wall", "audio routing", "ptp", "refresh rate"),
    Domain.PROJECTION: ("projection mapping", "homography", "throw ratio", "lens shift", "projector overlap",
                        "warp blend", "control points", "mapping surface", "pixel density"),
    Domain.FILM: ("cinematography", "shutter angle", "shot composition", "proxy edit", "image sequence", "capture codec",
                  "conform", "cinema delivery", "continuity edit"),
    Domain.CODE: ("creative coding", "shader", "glsl", "wgsl", "fragment shader", "particle system", "webgpu", "feedback buffer"),
    Domain.HISTORY: ("visual music", "expanded cinema", "video art", "archive attribution", "art history", "festival history",
                     "historical movement", "artist credit", "archival chronology"),
    Domain.JOURNALISM: ("editorial brief", "story pitch", "fact check", "interview questions", "quotation", "correction notice",
                        "reporting", "editorial source", "copy edit"),
}
INTENTS = {
    Intent.DIAGNOSE: ("diagnose", "troubleshoot", "debug", "fails", "flicker"),
    Intent.ESTIMATE: ("estimate", "calculate", "compute", "how much"),
    Intent.PLAN: ("plan", "outline", "prepare", "design", "draft"),
    Intent.VERIFY: ("verify", "check", "corroborate", "attribute", "confirm"),
}
EXPLICIT = re.compile(r"[;!?\n]+|\.(?=\s+|$)|\s+(?:and then|and also|then)\s+", re.IGNORECASE)
CONNECTORS = re.compile(r"\s+(?:as well as|and|also)\s+", re.IGNORECASE)


def tokens(value: str) -> frozenset[str]:
    return frozenset(re.findall(r"[^\W_]+", normalize(value), re.UNICODE))


def _rank(value: str) -> tuple[tuple[Domain, int], ...]:
    words = " " + " ".join(re.findall(r"[^\W_]+", normalize(value), re.UNICODE)) + " "
    weight = {}
    for domain, cues in SIGNALS.items():
        matches = [cue for cue in cues if f" {cue} " in words]
        # Count a nested term once, such as shader within fragment shader.
        weight[domain] = sum((3 if " " in cue else 2) for cue in matches
                             if not any(f" {cue} " in f" {other} " for other in matches if cue != other))
    return tuple(sorted(weight.items(), key=lambda pair: (-pair[1], pair[0])))


@dataclass(frozen=True)
class Request:
    query: str
    version: str | None = None

    def __post_init__(self) -> None:
        text(self.query, limit=1024)
        if self.version is not None:
            text(self.version, limit=64)


@dataclass(frozen=True)
class Task:
    query: str
    family: Family
    domain: Domain
    intent: Intent
    confidence: float


@dataclass(frozen=True)
class RoutePlan:
    tasks: tuple[Task, ...] = ()
    reason: str | None = None


def _decompose(query: str, maximum: int) -> tuple[str, ...]:
    pieces = [segment.strip(" .,:") for segment in EXPLICIT.split(query) if segment.strip(" .,:")]
    split: list[str] = []
    for piece in pieces:
        clauses = CONNECTORS.split(piece)
        leaders = [_rank(clause)[0] for clause in clauses]
        # Split conjunctions only when all resulting clauses have actionable signals.
        if len(clauses) > 1 and len({domain for domain, _ in leaders}) > 1 and all(points >= 2 for _, points in leaders):
            split.extend(clause.strip() for clause in clauses)
        else:
            split.append(piece)
        if len(split) > maximum:
            raise ValueError("decomposition_limit")
    return tuple(split)


def _classify(piece: str) -> Task | None:
    scores = _rank(piece)
    (domain, top), (_, next_best) = scores[:2]
    family_scores = {family: max(points for branch, points in scores if FAMILIES[branch] is family) for family in Family}
    family = FAMILIES[domain]
    other_family = max(score for branch, score in family_scores.items() if branch is not family)
    if top < 2 or top - next_best < 2 or top - other_family < 2:
        return None
    language = " " + " ".join(re.findall(r"[^\W_]+", normalize(piece), re.UNICODE)) + " "
    signals = [(position, intent) for intent, cues in INTENTS.items() for cue in cues
               if (position := language.find(f" {cue} ")) >= 0]
    intent = min(signals)[1] if signals else Intent.EXPLAIN
    return Task(piece, family, domain, intent, round(min(.99, .50 + .08 * top + .04 * (top - next_best)), 2))


def plan(request: Request, maximum: int = 4) -> RoutePlan:
    if type(maximum) is not int or not 1 <= maximum <= 4:
        raise ValueError("invalid_decomposition_limit")
    try:
        parts = _decompose(request.query, maximum)
    except ValueError:
        return RoutePlan(reason="decomposition_limit")
    if not parts:
        return RoutePlan(reason="unqualified_or_ambiguous")
    tasks = []
    for piece in parts:
        task = _classify(piece)
        if task is None:
            return RoutePlan(reason="unqualified_or_ambiguous")
        tasks.append(task)
    return RoutePlan(tuple(tasks))
