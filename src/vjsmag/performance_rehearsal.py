"""Pure offline cue and fallback simulation. Advice never leaves the virtual show."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from itertools import groupby

from .performance import (
    Authority, Blend, Control, EffectKind, Evidence, Feature, Finding, Intent, Layer, Phase, Profile, Quantize,
    Show, Support, TransitionKind, exact,
)
from .signal_types import Protocol
from .software import identifier


@dataclass(frozen=True)
class Event:
    at: Fraction

    def __post_init__(self) -> None:
        exact(self.at)


@dataclass(frozen=True)
class Tempo(Event):
    bpm: Fraction

    def __post_init__(self) -> None:
        super().__post_init__()
        exact(self.bpm, lower=20, upper=300)


@dataclass(frozen=True)
class Clock(Event):
    locked: bool
    anchor: Fraction | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        if type(self.locked) is not bool or not self.locked and self.anchor is not None:
            raise ValueError("invalid_clock_observation")
        if self.anchor is not None:
            exact(self.anchor, upper=108_000)


@dataclass(frozen=True)
class SourceState(Event):
    source: str
    available: bool

    def __post_init__(self) -> None:
        super().__post_init__()
        identifier(self.source)
        if type(self.available) is not bool:
            raise ValueError("invalid_source_observation")


@dataclass(frozen=True)
class Trigger(Event):
    cue: str | None = None
    control: Control | None = None
    intended_beat: Fraction | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        if (self.cue is None) == (self.control is None) or self.control is not None and type(self.control) is not Control:
            raise ValueError("one_cue_or_controller_required")
        if self.cue is not None:
            identifier(self.cue)
        if self.intended_beat is not None:
            exact(self.intended_beat, upper=108_000)


@dataclass(frozen=True)
class TryFallback(Event):
    layer: str

    def __post_init__(self) -> None:
        super().__post_init__()
        identifier(self.layer)


class Decision(StrEnum):
    OBSERVED = "observed"
    SIMULATED = "simulated_cue"
    HELD = "hold"
    RESCHEDULE = "reschedule_in_copy"
    PREVIEW_FALLBACK = "preview_fallback"
    FALLBACK = "simulated_fallback"


@dataclass(frozen=True)
class Recommendation:
    at: Fraction
    decision: Decision
    reason: str
    step: str
    rollback: str
    uncertainty: str
    beat: Fraction | None
    phase: Phase | None
    next_at: Fraction | None
    active: tuple[tuple[str, str], ...]
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class Trace:
    show_id: str
    show_revision: str
    planned: Profile
    release: Profile
    decisions: tuple[Recommendation, ...]
    active: tuple[tuple[str, str], ...]
    simulated_only: bool = True
    operator_tests_executed: int = 0


def _suggest(
    decision: Decision, reason: str, step: str, rollback: str = "Keep the last saved offline snapshot.",
    uncertainty: str = "The rehearsal does not observe the venue, output, or equipment.",
) -> tuple[Decision, str, str, str, str]:
    return decision, reason, step, rollback, uncertainty


_ADVICE = {
    "tempo_observed": _suggest(Decision.OBSERVED, "tempo_observed", "Recalculate unresolved planned cue times in the rehearsal copy.",
                              uncertainty="The predicted grid assumes the most recent synthetic BPM stays constant."),
    "clock_unconfirmed": _suggest(Decision.OBSERVED, "clock_unconfirmed", "Preserve the offline cue order and request a phase observation."),
    "clock_anchored": _suggest(Decision.OBSERVED, "clock_anchored", "Compare the declared phase with the cue sheet."),
    "source_available": _suggest(Decision.OBSERVED, "source_available", "Preview the recovered source in the copied show before proposing a new cue."),
    "inactive_source_missing": _suggest(Decision.OBSERVED, "inactive_source_missing", "Mark the source unavailable on the rehearsal cue sheet."),
    "source_lost": _suggest(Decision.PREVIEW_FALLBACK, "source_lost", "Preview the reserved layer fallback in the rehearsal copy.",
                            "Leave the layer held if the fallback preview cannot be checked."),
    "fallback_simulated": _suggest(Decision.FALLBACK, "fallback_simulated", "Record the explicitly requested offline fallback transition.",
                                   "Return to the saved preview state with the unavailable source held."),
    "fallback_already_active": _suggest(Decision.OBSERVED, "fallback_already_active", "Keep the already selected virtual fallback."),
    "cue_simulated": _suggest(Decision.SIMULATED, "cue_simulated", "Record the virtual cue and compare its composition and pacing.",
                              "Restore the prior layer state in the rehearsal copy."),
    "profile_mismatch": _suggest(Decision.HELD, "profile_mismatch", "Find a reviewed procedure for the exact application edition, release and environment.",
                                 uncertainty="The declared show and observed platform differ."),
    "evidence_missing": _suggest(Decision.HELD, "evidence_missing", "Find a dated primary reference or an authorized exact-release test.",
                                 uncertainty="One or more requested operations lack current version-matched evidence."),
    "evidence_conflict": _suggest(Decision.HELD, "evidence_conflict", "Review the conflicting sources for the exact release and environment.",
                                  uncertainty="Reviewed behavior disagrees. Compatibility is unresolved."),
    "explicitly_unsupported": _suggest(Decision.HELD, "explicitly_unsupported", "Keep the current snapshot and choose a separately documented workflow.",
                                       uncertainty="Reviewed evidence excludes an operation on this exact profile."),
    "unknown_cue": _suggest(Decision.HELD, "unknown_cue", "Reconcile the requested cue ID with the copied show file."),
    "unknown_source": _suggest(Decision.HELD, "unknown_source", "Confirm which declared source the observation refers to."),
    "unmapped_control": _suggest(Decision.HELD, "unmapped_control", "Review the exact control address in the copied mapping table."),
    "ambiguous_control": _suggest(Decision.HELD, "ambiguous_control", "Resolve the duplicate mapping in a copy before retrying a virtual cue."),
    "source_missing": _suggest(Decision.HELD, "source_missing", "Hold the cue and check the approved offline preview source."),
    "fallback_unavailable": _suggest(Decision.HELD, "fallback_unavailable", "Hold the affected layer and raise the missing fallback with the operator.",
                                     uncertainty="No ready, predesignated fallback is available for that layer."),
    "clock_not_locked": _suggest(Decision.HELD, "clock_not_locked", "Observe a reference beat and phase before planning a quantized cue.",
                                  uncertainty="The current tempo alone cannot establish beat phase."),
    "grid_mismatch": _suggest(Decision.RESCHEDULE, "grid_mismatch", "Move the rehearsal cue to the next grid boundary shown in the report.",
                              "Keep the existing cue sheet until the revised time is checked.",
                              "The next time assumes unchanged tempo and phase."),
    "planned_beat_mismatch": _suggest(Decision.HELD, "planned_beat_mismatch", "Reconcile the promised beat with the observed beat and the revised cue sheet.",
                                      uncertainty="A grid-aligned trigger can still miss the intended musical moment."),
    "transition_busy": _suggest(Decision.HELD, "transition_busy", "Preview the next cue after the current transition finishes."),
    "transition_missing_base": _suggest(Decision.HELD, "transition_missing_base", "Review a transition with an available starting layer."),
    "feedback_unbounded": _suggest(Decision.HELD, "feedback_unbounded", "Keep the loop bypassed in the offline copy and check its configured bound.",
                                    uncertainty="The fixture's feedback bound is absent or at least one."),
    "outside_section": _suggest(Decision.HELD, "outside_section", "Place this cue within an authored rehearsal section."),
    "improvisation_closed": _suggest(Decision.HELD, "improvisation_closed", "Hold the planned visual or mark a later improvisation window."),
    "pacing_too_dense": _suggest(Decision.HELD, "pacing_too_dense", "Leave space for the prior cue before revising the next mark."),
    "section_intensity": _suggest(Decision.HELD, "section_intensity", "Preview a lower-intensity variation within the authored section."),
    "additive_headroom": _suggest(Decision.HELD, "additive_headroom", "Preview a lower-opacity or non-additive version in the rehearsal copy.",
                                   uncertainty="The composition score is a planning check, without a photometric measurement."),
}


def _feedback_unbounded(layer: Layer) -> bool:
    return any(item.kind is EffectKind.FEEDBACK and (item.feedback_gain is None or item.feedback_gain >= 1)
               for item in layer.effects)


class _State:
    def __init__(self, show: Show, observed: Profile, evidence: Evidence) -> None:
        self.show, self.profile, self.evidence = show, observed, evidence
        self.sources = {item.id: item for item in show.sources}
        self.available = {item.id for item in show.sources if item.initially_available}
        self.cues = {item.id: item for item in show.cues}
        self.clips = {item.id: item for item in show.clips}
        self.layers = {item.id: item for item in show.layers}
        self.fallbacks = {item.layer: item.clip for item in show.fallbacks}
        self.active = {self.clips[item].layer: item for item in show.initial_clips if self.clips[item].source in self.available}
        self.transitions: dict[str, tuple[Fraction, str | None]] = {}
        self.layer_changed: dict[str, Fraction] = {}
        self.last_cue: Fraction | None = None
        self.bpm, self.anchor, self.beat_origin = show.bpm, Fraction(0), Fraction(0)
        self.locked = True  # A declared zero beat for the initial virtual clock.

    def beat_at(self, at: Fraction) -> Fraction:
        return self.beat_origin + (at - self.anchor) * self.bpm / 60

    def result(self, at: Fraction, reason: str, findings: tuple[Finding, ...] = (),
               *, next_at: Fraction | None = None) -> Recommendation:
        decision, reason, step, rollback, uncertainty = _ADVICE[reason]
        phase = next((item.phase for item in self.show.sections if item.start <= at < item.end), None)
        return Recommendation(at, decision, reason, step, rollback, uncertainty, self.beat_at(at) if self.locked else None,
                              phase, next_at, tuple(sorted(self.active.items())), findings)

    def verify(self, at: Fraction, features: set[Feature]) -> tuple[Recommendation | None, tuple[Finding, ...]]:
        if self.profile != self.show.profile:
            return self.result(at, "profile_mismatch"), ()
        findings = tuple(self.evidence.lookup(self.profile, item) for item in sorted(features))
        fixture_scope = self.profile.release.product.startswith("fixture-") and self.profile.release.version.endswith("-synthetic")
        for expected, item in zip(sorted(features), findings, strict=True):
            if item.profile != self.profile or item.feature is not expected:
                return self.result(at, "evidence_missing"), ()
            if not fixture_scope and any(reference.authority is Authority.SYNTHETIC for reference in item.references):
                return self.result(at, "evidence_missing"), ()
        if any(item.support is Support.CONFLICT for item in findings):
            return self.result(at, "evidence_conflict", findings), findings
        if any(item.support is Support.UNSUPPORTED and item.references for item in findings):
            return self.result(at, "explicitly_unsupported", findings), findings
        if any(item.support is not Support.SUPPORTED or not item.references for item in findings):
            return self.result(at, "evidence_missing", findings), findings
        return None, findings

    def fallback(self, at: Fraction, layers: tuple[str, ...], *, execute: bool) -> Recommendation:
        if not layers or any(layer not in self.layers for layer in layers):
            return self.result(at, "fallback_unavailable")
        features = {Feature.RECOVERY, Feature.SHOW_FILE, Feature.LAYERS}
        effects = {effect.kind for layer in layers for effect in self.layers[layer].effects}
        if effects:
            features.add(Feature.EFFECT)
        if EffectKind.FEEDBACK in effects:
            features.add(Feature.FEEDBACK)
        blocked, findings = self.verify(at, features)
        if blocked:
            return blocked
        for layer in layers:
            backup = self.clips.get(self.fallbacks.get(layer, ""))
            if backup is None or backup.source not in self.available or not self.sources[backup.source].fallback_ready:
                return self.result(at, "fallback_unavailable", findings)
            if _feedback_unbounded(self.layers[layer]):
                return self.result(at, "feedback_unbounded", findings)
        if not execute:
            return self.result(at, "source_lost", findings)
        layer = layers[0]
        if self.active.get(layer) == self.fallbacks[layer]:
            return self.result(at, "fallback_already_active", findings)
        if self.layer_changed.get(layer) == at:
            return self.result(at, "pacing_too_dense", findings)
        self.active[layer] = self.fallbacks[layer]
        self.transitions.pop(layer, None)
        self.layer_changed[layer] = at
        return self.result(at, "fallback_simulated", findings)

    def source_state(self, event: SourceState) -> Recommendation:
        if event.source not in self.sources:
            return self.result(event.at, "unknown_source")
        if event.available:
            self.available.add(event.source)
            return self.result(event.at, "source_available")
        self.available.discard(event.source)
        affected = {layer for layer, clip in self.active.items() if self.clips[clip].source == event.source}
        affected.update(layer for layer, (_, previous) in self.transitions.items()
                        if previous is not None and self.clips[previous].source == event.source)
        for layer in affected:
            self.active.pop(layer, None)
            self.transitions.pop(layer, None)
        return (self.fallback(event.at, tuple(sorted(affected)), execute=False) if affected
                else self.result(event.at, "inactive_source_missing"))

    def trigger(self, event: Trigger) -> Recommendation:
        features = {Feature.SHOW_FILE, Feature.DECK, Feature.CUE, Feature.LAYERS, Feature.COMPOSITION, Feature.PACING, Feature.DRAMATURGY}
        cue_id = event.cue
        if self.profile != self.show.profile:
            return self.result(event.at, "profile_mismatch")
        if event.control:
            mapping = tuple(item for item in self.show.mappings if item.control == event.control)
            if len(mapping) != 1:
                return self.result(event.at, "ambiguous_control" if mapping else "unmapped_control")
            cue_id = mapping[0].cue
            features.add(Feature.MIDI if event.control.protocol is Protocol.MIDI else Feature.OSC)
            if event.control.protocol is Protocol.MIDI:
                features.add(Feature.MIDI_NOTE if event.control.key.startswith("note:") else Feature.MIDI_CC)
        cue = self.cues.get(cue_id or "")
        if cue is None:
            return self.result(event.at, "unknown_cue")
        clip = self.clips[cue.clip]
        layer = self.layers[clip.layer]
        effects = {item.kind for item in layer.effects}
        if cue.quantize is not Quantize.IMMEDIATE or event.intended_beat is not None:
            features.add(Feature.BEAT_GRID)
        if cue.quantize is Quantize.BEAT:
            features.add(Feature.BEAT_CUE)
        elif cue.quantize is Quantize.BAR:
            features.add(Feature.BAR_CUE)
        if cue.transition.kind is not TransitionKind.CUT:
            features.add(Feature.TRANSITION)
            features.add(Feature.CROSSFADE if cue.transition.kind is TransitionKind.CROSSFADE else Feature.DIP)
        if effects:
            features.add(Feature.EFFECT)
        if EffectKind.FEEDBACK in effects:
            features.add(Feature.FEEDBACK)
        if cue.intent is Intent.GUEST_HANDOFF:
            features.add(Feature.HANDOFF)
        if cue.intent is Intent.IMPROVISED:
            features.add(Feature.IMPROVISATION)
        blocked, findings = self.verify(event.at, features)
        if blocked:
            return blocked
        timing = self.timing(event, cue.quantize, findings)
        if timing:
            return timing
        if clip.source not in self.available:
            return self.result(event.at, "source_missing", findings)
        previous = self.active.get(layer.id)
        if layer.id in self.transitions:
            return self.result(event.at, "transition_busy", findings)
        if previous is None and cue.transition.kind is TransitionKind.CROSSFADE:
            return self.result(event.at, "transition_missing_base", findings)
        if _feedback_unbounded(layer):
            return self.result(event.at, "feedback_unbounded", findings)
        section = next((item for item in self.show.sections if item.start <= event.at < item.end), None)
        if section is None:
            return self.result(event.at, "outside_section", findings)
        if cue.intent is Intent.IMPROVISED and not section.improvised:
            return self.result(event.at, "improvisation_closed", findings)
        if clip.intensity > section.intensity_ceiling:
            return self.result(event.at, "section_intensity", findings)
        if (self.layer_changed.get(layer.id) == event.at
                or self.last_cue is not None and event.at - self.last_cue < section.minimum_cue_gap):
            return self.result(event.at, "pacing_too_dense", findings)
        if layer.blend is Blend.ADD:
            intensity = clip.intensity * layer.opacity + sum(
                self.clips[active].intensity * self.layers[other].opacity for other, active in self.active.items()
                if other != layer.id and self.layers[other].deck == layer.deck
            )
            if intensity > 1:
                return self.result(event.at, "additive_headroom", findings)
        self.active[layer.id] = clip.id
        self.last_cue = event.at
        self.layer_changed[layer.id] = event.at
        if cue.transition.seconds:
            self.transitions[layer.id] = (event.at + cue.transition.seconds, previous)
        return self.result(event.at, "cue_simulated", findings)

    def timing(self, event: Trigger, quantize: Quantize, findings: tuple[Finding, ...]) -> Recommendation | None:
        if quantize is Quantize.IMMEDIATE and event.intended_beat is None:
            return None
        if not self.locked:
            return self.result(event.at, "clock_not_locked", findings)
        beat = self.beat_at(event.at)
        period = self.show.beats_per_bar if quantize is Quantize.BAR else 1
        if event.intended_beat is not None and (
            event.intended_beat < beat or quantize is not Quantize.IMMEDIATE and event.intended_beat % period
        ):
            return self.result(event.at, "planned_beat_mismatch", findings)
        if event.intended_beat is not None and event.intended_beat > beat:
            return self.result(event.at, "grid_mismatch", findings,
                               next_at=event.at + (event.intended_beat - beat) * 60 / self.bpm)
        if quantize is not Quantize.IMMEDIATE and beat % period:
            target = (beat // period + 1) * period
            return self.result(event.at, "grid_mismatch", findings, next_at=event.at + (target - beat) * 60 / self.bpm)
        return None

    def apply(self, event: Event) -> Recommendation:
        self.transitions = {key: value for key, value in self.transitions.items() if value[0] > event.at}
        if isinstance(event, Tempo):
            self.beat_origin, self.anchor, self.bpm = self.beat_at(event.at), event.at, event.bpm
            return self.result(event.at, "tempo_observed")
        if isinstance(event, Clock):
            self.locked = event.locked and event.anchor is not None
            if self.locked and event.anchor is not None:
                self.beat_origin, self.anchor = event.anchor, event.at
            return self.result(event.at, "clock_anchored" if self.locked else "clock_unconfirmed")
        if isinstance(event, SourceState):
            return self.source_state(event)
        if isinstance(event, TryFallback):
            return self.fallback(event.at, (event.layer,), execute=True)
        if isinstance(event, Trigger):
            return self.trigger(event)
        raise ValueError("unknown_rehearsal_event")


def simulate(show: Show, observed: Profile, events: tuple[Event, ...], evidence: Evidence) -> Trace:
    if len(events) > 256 or any(left.at > right.at for left, right in zip(events, events[1:])):
        raise ValueError("bounded_monotonic_rehearsal_events_required")
    state = _State(show, observed, evidence)
    output: list[Recommendation] = []
    order = {Clock: 0, Tempo: 1, SourceState: 2, Trigger: 3, TryFallback: 3}
    for _, group in groupby(events, key=lambda item: item.at):
        simultaneous = tuple(group)
        sources = [item.source for item in simultaneous if isinstance(item, SourceState)]
        if (len(sources) != len(set(sources)) or sum(type(item) is Clock for item in simultaneous) > 1
                or sum(type(item) is Tempo for item in simultaneous) > 1):
            raise ValueError("ambiguous_simultaneous_observations")
        if any(type(item) not in order for item in simultaneous):
            raise ValueError("unknown_rehearsal_event")
        output.extend(state.apply(item) for item in sorted(simultaneous, key=lambda item: order[type(item)]))
    return Trace(show.id, show.revision, show.profile, observed, tuple(output), tuple(sorted(state.active.items())))
