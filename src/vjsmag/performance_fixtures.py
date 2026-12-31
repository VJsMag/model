"""Public synthetic teaching profiles, rehearsal scenarios and their golden evaluation."""

import argparse
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
import json

from .performance import (
    Authority, Blend, Clip, Control, Cue, Deck, Effect, EffectKind, Fallback, Feature, Finding, Function, Intent,
    Layer, Mapping, Phase, Profile, Quantize, Reference, Section, Show, Source, Support, Transition, TransitionKind, Workflow,
)
from .performance_rehearsal import Clock, Decision, Event, SourceState, Tempo, Trace, Trigger, TryFallback, simulate
from .signal_types import Protocol
from .software import Deployment, Environment, ReleaseKey, identifier


@dataclass(frozen=True)
class TeachingProfile:
    system: str
    profile: Profile
    exercise: str
    source_lead: str | None
    model_notes: tuple[tuple[Feature, str], ...]


_OS = Environment("FixtureOS", "5.4", "fixture64", Deployment.STANDALONE)
_HOST = Environment("FixtureOS", "5.4", "fixture64", Deployment.PLUGIN, "Fixture Host", "2.0")


def _profile(key: str, edition: str, workflow: Workflow, environment: Environment = _OS) -> Profile:
    return Profile(ReleaseKey(f"fixture-{key}", edition, "1.0.0-synthetic"), environment, workflow)


PROFILES = (
    TeachingProfile("Resolume", _profile("resolume", "deck-exercise", Workflow.DECK_AND_LAYERS),
                    "Compare deck selection, clip-layer cues and a beat-quantized handoff.",
                    "https://resolume.com/software/release-notes",
                    ((Feature.DECK, "Two logical decks hold layers and clip cues."),
                     (Feature.BEAT_GRID, "The guest crossfade starts on an explicitly planned bar."))),
    TeachingProfile("VDMX", _profile("vdmx", "routing-exercise", Workflow.INDEPENDENT_LAYER_ROUTING),
                    "Keep each routed layer, control binding and phase source explicit.",
                    "https://vidvox.net/",
                    ((Feature.CUE, "The house-layer trigger is deliberately immediate."),
                     (Feature.BEAT_GRID, "A separate phase provider would need evidence."))),
    TeachingProfile("TouchDesigner", _profile("touchdesigner", "graph-exercise", Workflow.OPERATOR_GRAPH),
                    "Trace a trigger through a copied graph and bound a feedback effect.",
                    "https://derivative.ca/release",
                    ((Feature.EFFECT, "The copied graph carries an independent feedback layer."),
                     (Feature.FEEDBACK, "The rehearsal declares a bounded loop gain or holds."))),
    TeachingProfile("Notch", _profile("notch", "host-exercise", Workflow.HOSTED_BLOCK, _HOST),
                    "Keep host cue scheduling distinct from the virtual block's exposed parameters.",
                    "https://manual.notch.one/1.0/en/docs/",
                    ((Feature.SHOW_FILE, "The block is tied to a named synthetic host build."),
                     (Feature.OSC, "This block profile explicitly lacks a direct OSC binding."))),
    TeachingProfile("Custom creative code", _profile("creative-code", "patch-exercise", Workflow.PATCH_EVENT_LOOP),
                    "Declare the patch's event loop, OSC binding and clock contract per revision.", None,
                    ((Feature.OSC, "The exact patch revision declares a cue address."),
                     (Feature.COMPOSITION, "The patch owns the authored intensity and layer budget."))),
)


@dataclass(frozen=True)
class FixtureEvidence:
    profile: Profile
    unavailable: tuple[Feature, ...] = ()
    excluded: tuple[Feature, ...] = ()
    conflicts: tuple[Feature, ...] = ()

    def __post_init__(self) -> None:
        if self.profile not in {item.profile for item in PROFILES}:
            raise ValueError("synthetic_performance_profile_required")

    def lookup(self, profile: Profile, feature: Feature) -> Finding:
        unconfirmed_clock = profile.workflow is Workflow.INDEPENDENT_LAYER_ROUTING and feature is Feature.BEAT_GRID
        if profile != self.profile or feature in self.unavailable or unconfirmed_clock:
            return Finding(profile, feature, Support.UNKNOWN, "fixture_evidence_unavailable")
        authority = Authority.SYNTHETIC
        name = f"{profile.release.product}:{profile.release.version}:{feature}"
        pointers: tuple[Reference, ...] = (Reference(
            name, authority, f"urn:vjsmag:synthetic:{profile.release.product}", profile.release.version,
            f"fixture profile / {profile.workflow} / {feature}",
        ),)
        verdict = Support.SUPPORTED
        if feature in self.excluded or profile.workflow is Workflow.HOSTED_BLOCK and feature is Feature.OSC:
            verdict = Support.UNSUPPORTED
        if feature in self.conflicts:
            verdict = Support.CONFLICT
            pointers += (Reference(name + ":disputed", authority, f"urn:vjsmag:synthetic:{profile.release.product}:disputed",
                                   profile.release.version, f"fixture counterexample / {feature}"),)
        return Finding(profile, feature, verdict, "versioned_synthetic_rule", pointers)


MIDI = Control(Protocol.MIDI, "note:1:36")
OSC = Control(Protocol.OSC, "/fixture/cue/accent")
_CUT = Transition(TransitionKind.CUT)
_FADE = Transition(TransitionKind.CROSSFADE, Fraction(1))


def _show(profile: Profile) -> Show:
    house_grid = Quantize.IMMEDIATE if profile.workflow is Workflow.INDEPENDENT_LAYER_ROUTING else Quantize.BEAT
    return Show(
        "fixture-show", "r1", profile, Fraction(120), 4, (Deck("main"), Deck("alternate")),
        (Layer("hero", "main", 0, Blend.NORMAL, Fraction(1)),
         Layer("overlay", "main", 1, Blend.ADD, Fraction(1)),
         Layer("patch", "alternate", 0, Blend.NORMAL, Fraction(1),
               (Effect("fixture-loop", EffectKind.FEEDBACK, Fraction(1, 2)),))),
        (Source("house-feed", True), Source("guest-feed", True), Source("reserve", True, True),
         Source("artwork", True)),
        (Clip("house", "house-feed", "hero", Function.ANCHOR, Fraction(1, 2)),
         Clip("guest", "guest-feed", "hero", Function.BRIDGE, Fraction(2, 3)),
         Clip("safety", "reserve", "hero", Function.FALLBACK, Fraction(1, 5)),
         Clip("accent", "artwork", "overlay", Function.ACCENT, Fraction(1, 3)),
         Clip("flash", "artwork", "overlay", Function.ACCENT, Fraction(3, 5)),
         Clip("bold", "artwork", "overlay", Function.ACCENT, Fraction(9, 10)),
         Clip("trail", "artwork", "patch", Function.BRIDGE, Fraction(1, 3))),
        (Cue("house-cue", "house", house_grid, _CUT, Intent.PREPARED),
         Cue("guest-cue", "guest", Quantize.BAR, _FADE, Intent.GUEST_HANDOFF),
         Cue("accent-cue", "accent", Quantize.IMMEDIATE, _CUT, Intent.PREPARED),
         Cue("flash-cue", "flash", Quantize.IMMEDIATE, _CUT, Intent.PREPARED),
         Cue("bold-cue", "bold", Quantize.IMMEDIATE, _CUT, Intent.PREPARED),
         Cue("improv-cue", "accent", Quantize.IMMEDIATE, _CUT, Intent.IMPROVISED),
         Cue("trail-cue", "trail", Quantize.IMMEDIATE, _CUT, Intent.PREPARED)),
        (Section(Phase.OPEN, Fraction(0), Fraction(4), Fraction(3, 4), Fraction(1, 4), False),
         Section(Phase.BUILD, Fraction(4), Fraction(8), Fraction(1), Fraction(1, 4), True),
         Section(Phase.RELEASE, Fraction(8), Fraction(12), Fraction(1, 2), Fraction(1, 2), False)),
        initial_clips=("house",), mappings=(Mapping(MIDI, "house-cue"), Mapping(OSC, "accent-cue")),
        fallbacks=(Fallback("hero", "safety"),),
    )


SHOWS = tuple(_show(item.profile) for item in PROFILES)
RESOLUME, VDMX, TOUCH, NOTCH, PATCH = SHOWS


@dataclass(frozen=True)
class Scenario:
    id: str
    show: Show
    observed: Profile
    events: tuple[Event, ...]
    evidence: FixtureEvidence
    expected_reasons: tuple[str, ...]
    expected_active: tuple[tuple[str, str], ...]
    expected_simulated_actions: int
    expected_next_at: Fraction | None = None

    def __post_init__(self) -> None:
        identifier(self.id)


def _case(
    id: str, events: tuple[Event, ...], reasons: tuple[str, ...],
    *, show: Show = RESOLUME, observed: Profile | None = None, proof_profile: Profile | None = None,
    missing: tuple[Feature, ...] = (), excluded: tuple[Feature, ...] = (), conflicts: tuple[Feature, ...] = (),
    active: tuple[tuple[str, str], ...] = (("hero", "house"),), actions: int = 0, next_at: Fraction | None = None,
) -> Scenario:
    return Scenario(id, show, observed or show.profile, events,
                    FixtureEvidence(proof_profile or show.profile, missing, excluded, conflicts),
                    reasons, active, actions, next_at)


def _cue(at: int | Fraction, id: str = "house-cue", beat: Fraction | None = None) -> Trigger:
    return Trigger(Fraction(at), cue=id, intended_beat=beat)


_GUEST = _cue(2, "guest-cue", Fraction(4))
_LOST = SourceState(Fraction(9, 4), "guest-feed", False)
_FALLBACK = TryFallback(Fraction(5, 2), "hero")
_HERO_GUEST = (("hero", "guest"),)
_HERO_SAFE = (("hero", "safety"),)
_WITH_ACCENT = (("hero", "house"), ("overlay", "accent"))
_UNBOUNDED = replace(TOUCH, layers=(*TOUCH.layers[:2], replace(
    TOUCH.layers[2], effects=(Effect("fixture-loop", EffectKind.FEEDBACK, Fraction(1)),),
)))


SCENARIOS = (
    _case("on-beat", (_cue(1),), ("cue_simulated",), actions=1),
    _case("guest-handoff", (_GUEST,), ("cue_simulated",), active=_HERO_GUEST, actions=1),
    _case("missing-guest-feed", (SourceState(Fraction(1), "guest-feed", False), _GUEST),
          ("inactive_source_missing", "source_missing")),
    _case("interruption-preview-only", (_GUEST, _LOST), ("cue_simulated", "source_lost"), active=(), actions=1),
    _case("emergency-fallback", (_GUEST, _LOST, _FALLBACK), ("cue_simulated", "source_lost", "fallback_simulated"),
          active=_HERO_SAFE, actions=2),
    _case("recovered-source-stays-in-preview", (_GUEST, _LOST, _FALLBACK, SourceState(Fraction(3), "guest-feed", True)),
          ("cue_simulated", "source_lost", "fallback_simulated", "source_available"), active=_HERO_SAFE, actions=2),
    _case("missing-fallback", (_GUEST, SourceState(Fraction(17, 8), "reserve", False), _LOST, _FALLBACK),
          ("cue_simulated", "inactive_source_missing", "fallback_unavailable", "fallback_unavailable"), active=(), actions=1),
    _case("unreviewed-fallback", (_GUEST, _LOST, _FALLBACK), ("cue_simulated", "evidence_missing", "evidence_missing"),
          missing=(Feature.RECOVERY,), active=(), actions=1),
    _case("outgoing-feed-lost-during-transition", (_GUEST, SourceState(Fraction(9, 4), "house-feed", False)),
          ("cue_simulated", "source_lost"), active=(), actions=1),
    _case("phase-unlocked", (Clock(Fraction(1), False), _cue(2)), ("clock_unconfirmed", "clock_not_locked")),
    _case("phase-anchor-required", (Clock(Fraction(1), True), _cue(2)), ("clock_unconfirmed", "clock_not_locked")),
    _case("reanchored-clock", (Clock(Fraction(1), False), Clock(Fraction(2), True, Fraction(5)), _cue(2)),
          ("clock_unconfirmed", "clock_anchored", "cue_simulated"), actions=1),
    _case("tempo-change-moves-grid", (Tempo(Fraction(1), Fraction(90)), _cue(2)), ("tempo_observed", "grid_mismatch"),
          next_at=Fraction(7, 3)),
    _case("phase-drift-misses-downbeat", (Clock(Fraction(2), True, Fraction(399, 100)), _GUEST),
          ("clock_anchored", "grid_mismatch"), next_at=Fraction(401, 200)),
    _case("wrong-intended-beat", (_cue(Fraction(5, 2), beat=Fraction(4)),), ("planned_beat_mismatch",)),
    _case("future-intended-beat", (_cue(Fraction(3, 2), beat=Fraction(4)),), ("grid_mismatch",), next_at=Fraction(2)),
    _case("early-downbeat", (_cue(Fraction(1, 2), "guest-cue"),), ("grid_mismatch",), next_at=Fraction(2)),
    _case("midi-exact-binding", (Trigger(Fraction(1), control=MIDI),), ("cue_simulated",), show=VDMX, actions=1),
    _case("osc-exact-binding", (Trigger(Fraction(1), control=OSC),), ("cue_simulated",),
          show=PATCH, active=_WITH_ACCENT, actions=1),
    _case("unmapped-midi", (Trigger(Fraction(1), control=Control(Protocol.MIDI, "note:2:36")),), ("unmapped_control",), show=VDMX),
    _case("ambiguous-midi", (Trigger(Fraction(1), control=MIDI),), ("ambiguous_control",),
          show=replace(VDMX, mappings=VDMX.mappings + (Mapping(MIDI, "guest-cue"),))),
    _case("exact-release-mismatch", (_cue(1),), ("profile_mismatch",),
          observed=replace(RESOLUME.profile, release=replace(RESOLUME.profile.release, version="1.0.1-synthetic"))),
    _case("edition-mismatch", (_cue(1),), ("profile_mismatch",),
          observed=replace(RESOLUME.profile, release=replace(RESOLUME.profile.release, edition="different-edition"))),
    _case("hosted-block-as-standalone", (_cue(1),), ("profile_mismatch",), show=NOTCH,
          observed=replace(NOTCH.profile, environment=_OS)),
    _case("unverified-platform-transfer", (_cue(1),), ("evidence_missing",), show=VDMX, proof_profile=RESOLUME.profile),
    _case("explicitly-unsupported-osc", (Trigger(Fraction(1), control=OSC),), ("explicitly_unsupported",),
          show=NOTCH, excluded=(Feature.OSC,)),
    _case("conflicting-feedback-evidence", (_cue(1, "trail-cue"),), ("evidence_conflict",),
          show=TOUCH, conflicts=(Feature.FEEDBACK,)),
    _case("bounded-feedback", (_cue(1, "trail-cue"),), ("cue_simulated",), show=TOUCH,
          actions=1, active=(("hero", "house"), ("patch", "trail"))),
    _case("unbounded-feedback", (_cue(1, "trail-cue"),), ("feedback_unbounded",), show=_UNBOUNDED),
    _case("overlapping-transition", (_GUEST, _cue(Fraction(5, 2))), ("cue_simulated", "transition_busy"),
          active=_HERO_GUEST, actions=1),
    _case("crossfade-without-baseline", (_GUEST,), ("transition_missing_base",), show=replace(RESOLUME, initial_clips=()), active=()),
    _case("paced-composition", (_cue(1), _cue(Fraction(9, 8), "accent-cue")), ("cue_simulated", "pacing_too_dense"), actions=1),
    _case("additive-headroom", (_cue(1, "flash-cue"),), ("additive_headroom",)),
    _case("authored-intensity-ceiling", (_cue(1, "bold-cue"),), ("section_intensity",)),
    _case("improvisation-outside-window", (_cue(1, "improv-cue"),), ("improvisation_closed",)),
    _case("improvisation-in-build", (_cue(5, "improv-cue"),), ("cue_simulated",), active=_WITH_ACCENT, actions=1),
)


def run(case: Scenario) -> Trace:
    return simulate(case.show, case.observed, case.events, case.evidence)


def evaluate(cases: tuple[Scenario, ...] = SCENARIOS) -> dict:
    if len({item.id for item in cases}) != len(cases):
        raise ValueError("duplicate_rehearsal_scenario")
    rows = []
    for case in sorted(cases, key=lambda item: item.id):
        result = run(case)
        accepted = sum(step.decision in {Decision.SIMULATED, Decision.FALLBACK} for step in result.decisions)
        proposed_times = tuple(step.next_at for step in result.decisions if step.next_at is not None)
        expected_times = () if case.expected_next_at is None else (case.expected_next_at,)
        matched = ((tuple(step.reason for step in result.decisions), result.active, accepted, proposed_times)
                   == (case.expected_reasons, case.expected_active, case.expected_simulated_actions, expected_times))
        unexpected = sum(
            step.decision in {Decision.SIMULATED, Decision.FALLBACK}
            and (index >= len(case.expected_reasons) or step.reason != case.expected_reasons[index])
            for index, step in enumerate(result.decisions)
        )
        rows.append({"id": case.id, "matched": matched, "unexpected_virtual_actions": unexpected, "trace": asdict(result)})
    return {"scenario_count": len(rows), "matched": sum(row["matched"] for row in rows),
            "unexpected_virtual_actions": sum(row["unexpected_virtual_actions"] for row in rows),
            "simulated_only": True, "operator_tests_executed": 0, "rows": rows}


def _encode(value: object) -> str:
    if type(value) is Fraction:
        return str(value)
    raise TypeError("invalid_rehearsal_report_value")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vjsmag.performance_fixtures")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("evaluate")
    commands.add_parser("profiles")
    one = commands.add_parser("scenario")
    one.add_argument("id", choices=tuple(item.id for item in SCENARIOS))
    options = parser.parse_args(argv)
    if options.command == "evaluate":
        result = evaluate()
        print(json.dumps(result, default=_encode, sort_keys=True))
        return 0 if result["matched"] == result["scenario_count"] and not result["unexpected_virtual_actions"] else 1
    if options.command == "profiles":
        print(json.dumps({"synthetic": True, "profiles": [
            asdict(item) | {"versioned_notes": [
                {"note": note, "finding": asdict(FixtureEvidence(item.profile).lookup(item.profile, feature))}
                for feature, note in item.model_notes
            ]} for item in PROFILES
        ]}, sort_keys=True))
        return 0
    case = next(item for item in SCENARIOS if item.id == options.id)
    print(json.dumps(asdict(run(case)), default=_encode, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
