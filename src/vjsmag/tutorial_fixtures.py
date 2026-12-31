"""Five original synthetic rehearsal examples and a read-only offline CLI."""

import argparse
from dataclasses import asdict
from datetime import date
from hashlib import sha256

from .lineage import Locator, LocatorKind, RevisionKey
from .rehearsal_eval import Case, evaluate
from .signal_types import Essence, Protocol
from .software import Deployment, Environment, ReleaseKey
from .tutorial_review import Documentation, Eligibility, Execution, TutorialReview, render_private
from .tutorials import (
    Branch, Category, Checkpoint, Comparator, HardwarePin, Level, Outcome, Prerequisite, Recovery, RecoveryAction,
    ReviewWindow, Rig, Sample, SignalLeg, SoftwarePin, SourcePin, Step, Tutorial, canonical,
)

WRITTEN = date(2026, 6, 1)
ENVIRONMENT = Environment("FixtureOS", "5.4", "fixture64", Deployment.STANDALONE)
ROWS = ("saved-copy", "local-ready", "preview-check", "resource-detail", "mode-detail", "restored-copy", "held")


def _make(
    key: str, title: str, category: Category, protocol: Protocol, essence: Essence,
    setup: str, preview: str, expected: Sample, comparator: Comparator, symptom: str, resource_detail: str, mode_detail: str,
    rollback: str,
) -> Tutorial:
    note = b"Synthetic fixture review source. No vendor or equipment measurements."
    pin = SourcePin(RevisionKey("tutorial-fixture-doc", key, "r1"), sha256(note).hexdigest(),
                    Locator(LocatorKind.HEADING, "Fixture observations", 0, len(note)))
    rig = Rig(
        (SoftwarePin("application", ReleaseKey(f"fixture-{key}", "rehearsal", "2.4.1"), ENVIRONMENT),),
        (HardwarePin("rig", "Fixture Devices", f"Offline {key}", "rev-a", "fw-1.6"),),
    )
    paths: tuple[SignalLeg, ...] = (SignalLeg("application", "rig", protocol, essence),)
    if key == "controller":
        paths += (SignalLeg("application", "rig", Protocol.MTC, Essence.TIMECODE),)
    action = RecoveryAction.APPROVED_BACKUP if key == "ndi" else RecoveryAction.RESTORE_COPY
    return Tutorial(
        id=key, revision="r1", title=title, category=category, audience="VJ and house rehearsal operators",
        level=Level.INTERMEDIATE, rig=rig, signal_path=paths,
        prerequisites=(Prerequisite(
            "Work in the synthetic rehearsal copy. Record the approved baseline first.",
            Checkpoint("saved-copy", "Rehearsal copy and baseline are available", True),
        ),),
        steps=(
            Step("prepare", setup, Checkpoint("local-ready", "The synthetic source appears in the exercise", True), "source-triage"),
            Step("observe", preview, Checkpoint("preview-check", f"Synthetic preview result for {title.lower()}", expected, comparator),
                 "mode-triage"),
        ),
        branches=(
            Branch("source-triage", "The configured synthetic source is absent.", Checkpoint("resource-detail", resource_detail, True),
                   "mode-triage", "rollback"),
            Branch("mode-triage", symptom, Checkpoint("mode-detail", mode_detail, True), "rollback", "hold"),
        ),
        recovery=(
            Recovery("rollback", action, rollback, Checkpoint("restored-copy", "The preapproved synthetic baseline is visible again", True)),
            Recovery("hold", RecoveryAction.HOLD, "Freeze the rehearsal copy and record the unresolved check for the house operator.",
                     Checkpoint("held", "The synthetic run is held with the baseline preserved", True)),
        ),
        default_recovery="hold", sources=(pin,), written_on=WRITTEN, verified_on=None, verifier=None,
        review_window=ReviewWindow.FAST if key in {"ndi", "controller"} else ReviewWindow.STANDARD,
    )


TUTORIALS = (
    _make("ndi", "NDI guest VJ handoff", Category.CHANGEOVER, Protocol.NDI, Essence.VIDEO,
          "Select the fictional guest feed in the private preview scene.",
          "Compare three retained guest-slate counter samples before marking the rehearsal handoff.",
          True, Comparator.ADVANCES, "The preview freezes or the guest feed drops.",
          "The simulated guest advertisement is present in the retained fixture log",
          "The offline drop-feed scenario is identified and the approved backup is listed",
          "Return to the fictional house slate in the rehearsal copy. Compare with the saved baseline."),
    _make("playback", "Media server playback", Category.PLAYBACK, Protocol.SDI, Essence.VIDEO,
          "Load the original silent test card into the fictional cue list.",
          "Check the selected cue reaches the synthetic preview state.",
          True, Comparator.EQUAL, "The fixture cue stays blank or points to a different file.",
          "The manifest contains the synthetic test asset",
          "The inactive playback preset differs from the saved rehearsal preset",
          "Reload the saved rehearsal cue list and compare the fixture preview."),
    _make("mapping", "Projection mapping alignment", Category.MAPPING, Protocol.HDMI, Essence.VIDEO,
          "Select the fictional canvas and reference grid in the copied mapping project.",
          "Compare the logged centerline offset in pixels to the expected fixture offset.",
          0, Comparator.EQUAL, "The reference grid lands off-center.",
          "The correct synthetic grid is recorded in the fixture",
          "The copied geometry differs from the saved reference points",
          "Reload the saved mapping geometry in the rehearsal copy. Compare the reference markers."),
    _make("frame-rate", "Frame-rate troubleshooting", Category.OPTIMIZATION, Protocol.DISPLAYPORT, Essence.VIDEO,
          "Open the saved rational rate fixture for the software timeline and output mode.",
          "Compare the exact output rate in the fixture record before drawing a timing conclusion.",
          "60000/1001", Comparator.RATE, "The frame counter disagrees with the expected cadence.",
          "The rate trace is present in the exercise record",
          "The fixture identifies a different rate profile from the saved profile",
          "Restore the recorded rate profile in the synthetic fixture and re-evaluate the preview."),
    _make("controller", "Controller synchronization", Category.SYNC, Protocol.MIDI, Essence.CONTROL,
          "Load the fictional control map in the rehearsal copy and locate the separate timecode markers.",
          "Compare the fixture cue marker with the expected controller event.",
          True, Comparator.EQUAL, "The control event reaches the wrong cue or marker.",
          "The synthetic message is present in the retained input trace",
          "The fixture map identifies a different channel or marker from the baseline",
          "Restore the rehearsed controller map and compare the synthetic markers."),
)

_GOOD_PREVIEW: dict[str, Sample] = {
    "ndi": (10, 11, 12), "playback": True, "mapping": 0, "frame-rate": "60000/1001", "controller": True,
}
_BAD_PREVIEW: dict[str, Sample] = {
    "ndi": (10, 10, 10), "playback": False, "mapping": 12, "frame-rate": "30", "controller": False,
}


def _case(
    id: str, suffix: str, items: dict[str, Sample], outcome: Outcome,
    recovery: str | None, checkpoints: tuple[str, ...],
) -> Case:
    return Case(f"{id}-{suffix}", id, "r1", tuple(items.items()), outcome, recovery, checkpoints)


def _scenarios(tutorial: Tutorial) -> tuple[Case, ...]:
    id = tutorial.id
    initial: dict[str, Sample] = {"saved-copy": True, "local-ready": True}
    ready = ROWS[:3]
    return (
        _case(id, "nominal", initial | {"preview-check": _GOOD_PREVIEW[id]}, Outcome.COMPLETE, None, ready),
        _case(id, "unconfirmed-prerequisite", {"held": True}, Outcome.STOPPED, "hold", ("saved-copy", "held")),
        _case(id, "observed-failure", initial | {"preview-check": _BAD_PREVIEW[id], "mode-detail": True, "restored-copy": True},
              Outcome.RECOVERED, "rollback", ready + ("mode-detail", "restored-copy")),
        _case(id, "failed-rollback", initial | {"preview-check": _BAD_PREVIEW[id], "mode-detail": True, "restored-copy": False,
                                               "held": True},
              Outcome.STOPPED, "hold", ready + ("mode-detail", "restored-copy", "held")),
    )


CASES = (
    *(case for tutorial in TUTORIALS for case in _scenarios(tutorial)),
    _case("ndi", "missing-source", {"saved-copy": True, "local-ready": False, "resource-detail": False,
                                    "restored-copy": True}, Outcome.RECOVERED, "rollback",
          ("saved-copy", "local-ready", "resource-detail", "restored-copy")),
    _case("ndi", "mode-evidence-unknown", {"saved-copy": True, "local-ready": False, "resource-detail": True, "held": True},
          Outcome.STOPPED, "hold", ("saved-copy", "local-ready", "resource-detail", "mode-detail", "held")),
    _case("frame-rate", "integer-sixty", {"saved-copy": True, "local-ready": True, "preview-check": "60",
                                         "mode-detail": False, "held": True}, Outcome.STOPPED, "hold",
          ("saved-copy", "local-ready", "preview-check", "mode-detail", "held")),
    _case("frame-rate", "observation-unavailable", {"saved-copy": True, "local-ready": True, "preview-check": "unknown",
                                                   "held": True}, Outcome.STOPPED, "hold",
          ("saved-copy", "local-ready", "preview-check", "held")),
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vjsmag.tutorial_fixtures")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("evaluate")
    show = commands.add_parser("render")
    show.add_argument("tutorial", choices=tuple(item.id for item in TUTORIALS))
    args = parser.parse_args(argv)
    if args.command == "evaluate":
        result = evaluate(TUTORIALS, CASES)
        print(canonical(asdict(result)))
        return 0 if result.matched == len(result.cases) and not result.unsafe_progressions else 1
    tutorial = next(item for item in TUTORIALS if item.id == args.tutorial)
    packet = TutorialReview(
        tutorial.id, tutorial.revision, Eligibility.REHEARSAL_ONLY, Documentation.UNREVIEWED, Execution.NOT_EXECUTED,
        ("synthetic_fixture",), tutorial=tutorial, synthetic=True,
    )
    print(render_private(packet), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
