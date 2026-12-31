"""Contracts for VJ performance planning and exact-release evidence."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from fractions import Fraction
import re
from typing import Protocol as Interface

from .decision_journal import Citation, DecisionJournal
from .lineage import SourceKind, text
from .signal_types import Protocol
from .software import AnswerStatus, Basis, Catalog, Environment, Facet, Question, ReleaseKey, identifier


def exact(value: Fraction, *, lower: int = 0, upper: int = 21_600) -> None:
    if type(value) is not Fraction or not lower <= value <= upper or value.denominator > 10**9:
        raise ValueError("invalid_rehearsal_quantity")


class Workflow(StrEnum):
    DECK_AND_LAYERS = "deck_and_layers"
    INDEPENDENT_LAYER_ROUTING = "independent_layer_routing"
    OPERATOR_GRAPH = "operator_graph"
    HOSTED_BLOCK = "hosted_block"
    PATCH_EVENT_LOOP = "patch_event_loop"


class Feature(StrEnum):
    DECK = "visual-deck"
    LAYERS = "clip-layers"
    SHOW_FILE = "show-file"
    CUE = "cueing"
    BEAT_GRID = "bpm-beat-grid"
    BEAT_CUE = "beat-quantized-cue"
    BAR_CUE = "bar-quantized-cue"
    TRANSITION = "transition"
    CROSSFADE = "crossfade"
    DIP = "dip-transition"
    EFFECT = "effect"
    MIDI = "midi-mapping"
    MIDI_NOTE = "midi-note-mapping"
    MIDI_CC = "midi-cc-mapping"
    OSC = "osc-mapping"
    HANDOFF = "guest-handoff"
    IMPROVISATION = "improvisation"
    DRAMATURGY = "audiovisual-dramaturgy"
    COMPOSITION = "visual-composition"
    PACING = "pacing"
    FEEDBACK = "feedback"
    RECOVERY = "performance-recovery"


@dataclass(frozen=True)
class Profile:
    release: ReleaseKey
    environment: Environment
    workflow: Workflow

    def __post_init__(self) -> None:
        if type(self.release) is not ReleaseKey or type(self.environment) is not Environment or type(self.workflow) is not Workflow:
            raise ValueError("exact_performance_profile_required")
        if self.release.version.casefold() in {"unknown", "latest", "unspecified", "unverified"}:
            raise ValueError("exact_performance_release_required")


class Authority(StrEnum):
    SYNTHETIC = "synthetic_fixture"
    DOCUMENTED = "documented_exact_release"
    OPERATOR = "independently_executed_exact_release"
    REVIEWED_REPORT = "reviewed_report"


class Support(StrEnum):
    SUPPORTED = "supported"
    UNSUPPORTED = "explicitly_unsupported"
    UNKNOWN = "unknown"
    CONFLICT = "conflicting"


@dataclass(frozen=True, order=True)
class Reference:
    id: str
    authority: Authority
    source: str
    revision: str
    locator: str

    def __post_init__(self) -> None:
        for value in (self.id, self.source, self.revision, self.locator):
            text(value)
        if type(self.authority) is not Authority:
            raise ValueError("invalid_performance_reference")


@dataclass(frozen=True)
class Finding:
    profile: Profile
    feature: Feature
    support: Support
    reason: str
    references: tuple[Reference, ...] = ()


class Evidence(Interface):
    def lookup(self, profile: Profile, feature: Feature) -> Finding: ...


@dataclass(frozen=True)
class CatalogueEvidence:
    """The host gates each cited source in its current private scope."""

    catalogue: Catalog
    journal: DecisionJournal
    on: date
    may_view: Callable[[Citation], bool]

    def lookup(self, profile: Profile, feature: Feature) -> Finding:
        topic = f"{profile.workflow.value.replace('_', '-')}-{feature.value}"
        answer = self.catalogue.answer(Question(profile.release, profile.environment, Facet.WORKFLOW, topic),
                                       on=self.on, journal=self.journal)
        if answer.status is AnswerStatus.CONFLICT:
            citations = tuple(citation for item in answer.observations for citation in (*item.citations, *item.contradictions))
            if not citations or not all(self.may_view(citation) for citation in citations):
                return Finding(profile, feature, Support.UNKNOWN, "source_permission_unavailable")
            return Finding(profile, feature, Support.CONFLICT, "reviewed_evidence_conflicts", _references(citations))
        if answer.status not in {AnswerStatus.DOCUMENTED, AnswerStatus.TESTED} or answer.supported is None:
            return Finding(profile, feature, Support.UNKNOWN, answer.reason)
        citations = tuple(citation for item in answer.observations for citation in item.citations
                          if item.fact.supported is answer.supported and item.fact.basis is not Basis.REPORTED)
        if not citations or not all(self.may_view(citation) for citation in citations):
            return Finding(profile, feature, Support.UNKNOWN, "source_permission_unavailable")
        verdict = Support.SUPPORTED if answer.supported else Support.UNSUPPORTED
        return Finding(profile, feature, verdict, "reviewed_exact_release", _references(citations))


def _references(citations: tuple[Citation, ...]) -> tuple[Reference, ...]:
    authority = {SourceKind.OFFICIAL_DOCUMENTATION: Authority.DOCUMENTED, SourceKind.MANUFACTURER: Authority.DOCUMENTED,
                 SourceKind.STANDARD: Authority.DOCUMENTED, SourceKind.REPRODUCED_TEST: Authority.OPERATOR}
    return tuple(sorted({
        Reference(cite.evidence_id, authority.get(cite.authority, Authority.REVIEWED_REPORT),
                  cite.reference, cite.source.revision, f"{cite.locator.kind}:{cite.locator.anchor} "
                  f"[{cite.locator.start},{cite.locator.end})"
                  + (f" page {cite.locator.page}" if cite.locator.page is not None else ""))
        for cite in citations
    }))


@dataclass(frozen=True)
class Deck:
    id: str

    def __post_init__(self) -> None:
        identifier(self.id)


class Blend(StrEnum):
    NORMAL = "normal"
    ADD = "add"
    MULTIPLY = "multiply"
    MASK = "mask"


class EffectKind(StrEnum):
    COLOR = "color"
    GEOMETRY = "geometry"
    FEEDBACK = "feedback"


@dataclass(frozen=True)
class Effect:
    id: str
    kind: EffectKind
    feedback_gain: Fraction | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        if type(self.kind) is not EffectKind:
            raise ValueError("invalid_performance_effect")
        if self.feedback_gain is not None:
            if self.kind is not EffectKind.FEEDBACK:
                raise ValueError("invalid_feedback_parameter")
            exact(self.feedback_gain, upper=4)


@dataclass(frozen=True)
class Layer:
    id: str
    deck: str
    order: int
    blend: Blend
    opacity: Fraction
    effects: tuple[Effect, ...] = ()

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.deck)
        if type(self.order) is not int or not 0 <= self.order <= 63 or type(self.blend) is not Blend:
            raise ValueError("invalid_performance_layer")
        exact(self.opacity, upper=1)
        if len(self.effects) > 16 or len({effect.id for effect in self.effects}) != len(self.effects):
            raise ValueError("invalid_layer_effects")


@dataclass(frozen=True)
class Source:
    id: str
    initially_available: bool
    fallback_ready: bool = False

    def __post_init__(self) -> None:
        identifier(self.id)
        if type(self.initially_available) is not bool or type(self.fallback_ready) is not bool:
            raise ValueError("invalid_performance_source")


class Function(StrEnum):
    ANCHOR = "anchor"
    ACCENT = "accent"
    BRIDGE = "bridge"
    FALLBACK = "fallback"


@dataclass(frozen=True)
class Clip:
    id: str
    source: str
    layer: str
    function: Function
    intensity: Fraction

    def __post_init__(self) -> None:
        for value in (self.id, self.source, self.layer):
            identifier(value)
        exact(self.intensity, upper=1)
        if type(self.function) is not Function:
            raise ValueError("invalid_clip_function")


class TransitionKind(StrEnum):
    CUT = "cut"
    CROSSFADE = "crossfade"
    DIP = "dip"


@dataclass(frozen=True)
class Transition:
    kind: TransitionKind
    seconds: Fraction = Fraction(0)

    def __post_init__(self) -> None:
        exact(self.seconds, upper=60)
        if type(self.kind) is not TransitionKind or (self.kind is TransitionKind.CUT) != (self.seconds == 0):
            raise ValueError("invalid_transition_duration")


class Quantize(StrEnum):
    IMMEDIATE = "immediate"
    BEAT = "beat"
    BAR = "bar"


class Intent(StrEnum):
    PREPARED = "prepared"
    GUEST_HANDOFF = "guest_handoff"
    IMPROVISED = "improvised"


@dataclass(frozen=True)
class Cue:
    id: str
    clip: str
    quantize: Quantize
    transition: Transition
    intent: Intent

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.clip)
        if type(self.quantize) is not Quantize or type(self.transition) is not Transition or type(self.intent) is not Intent:
            raise ValueError("invalid_performance_cue")


@dataclass(frozen=True, order=True)
class Control:
    protocol: Protocol
    key: str

    def __post_init__(self) -> None:
        text(self.key, limit=96)
        if self.protocol is Protocol.MIDI:
            parsed = re.fullmatch(r"(note|cc):([1-9]|1[0-6]):(0|[1-9][0-9]{0,2})", self.key)
            valid = bool(parsed and int(parsed[3]) <= 127)
        elif self.protocol is Protocol.OSC:
            valid = bool(re.fullmatch(r"(?:/[a-zA-Z0-9_-]+)+", self.key))
        else:
            valid = False
        if not valid:
            raise ValueError("invalid_controller_binding")


@dataclass(frozen=True)
class Mapping:
    control: Control
    cue: str

    def __post_init__(self) -> None:
        identifier(self.cue)
        if type(self.control) is not Control:
            raise ValueError("invalid_controller_mapping")


class Phase(StrEnum):
    OPEN = "open"
    BUILD = "build"
    RELEASE = "release"
    CODA = "coda"


@dataclass(frozen=True)
class Section:
    phase: Phase
    start: Fraction
    end: Fraction
    intensity_ceiling: Fraction
    minimum_cue_gap: Fraction
    improvised: bool

    def __post_init__(self) -> None:
        exact(self.start)
        exact(self.end)
        exact(self.intensity_ceiling, upper=1)
        exact(self.minimum_cue_gap, upper=60)
        if not self.start < self.end or type(self.phase) is not Phase or type(self.improvised) is not bool:
            raise ValueError("invalid_performance_section")


@dataclass(frozen=True)
class Fallback:
    layer: str
    clip: str

    def __post_init__(self) -> None:
        identifier(self.layer)
        identifier(self.clip)


@dataclass(frozen=True)
class Show:
    id: str
    revision: str
    profile: Profile
    bpm: Fraction
    beats_per_bar: int
    decks: tuple[Deck, ...]
    layers: tuple[Layer, ...]
    sources: tuple[Source, ...]
    clips: tuple[Clip, ...]
    cues: tuple[Cue, ...]
    sections: tuple[Section, ...]
    initial_clips: tuple[str, ...] = ()
    mappings: tuple[Mapping, ...] = ()
    fallbacks: tuple[Fallback, ...] = ()

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.revision)
        exact(self.bpm, lower=20, upper=300)
        if type(self.profile) is not Profile or type(self.beats_per_bar) is not int or not 1 <= self.beats_per_bar <= 32:
            raise ValueError("invalid_show_clock")
        for records in (self.decks, self.layers, self.sources, self.clips, self.cues):
            if not 1 <= len(records) <= 64 or len({item.id for item in records}) != len(records):
                raise ValueError("invalid_show_inventory")
        if not 1 <= len(self.sections) <= 32 or len(self.mappings) > 64 or len(self.fallbacks) > 64:
            raise ValueError("invalid_show_sections_or_bindings")
        if any(a.end > b.start for a, b in zip(self.sections, self.sections[1:])):
            raise ValueError("overlapping_performance_sections")
        decks, layers, sources, cues = tuple({item.id for item in records}
                                            for records in (self.decks, self.layers, self.sources, self.cues))
        clips = {clip.id: clip for clip in self.clips}
        if (any(item.deck not in decks for item in self.layers)
                or len({(item.deck, item.order) for item in self.layers}) != len(self.layers)
                or any(clip.source not in sources or clip.layer not in layers for clip in self.clips)
                or any(cue.clip not in clips or clips[cue.clip].function is Function.FALLBACK for cue in self.cues)
                or any(item.cue not in cues for item in self.mappings)):
            raise ValueError("unbound_show_record")
        if any(item not in clips for item in self.initial_clips) or len({
            clips[item].layer for item in self.initial_clips
        }) != len(self.initial_clips):
            raise ValueError("invalid_initial_layers")
        if (len({item.layer for item in self.fallbacks}) != len(self.fallbacks)
                or any(item.clip not in clips or clips[item.clip].layer != item.layer
                       or clips[item.clip].function is not Function.FALLBACK for item in self.fallbacks)):
            raise ValueError("invalid_fallback_scope")
