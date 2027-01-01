"""Deterministic mock evaluation and generation of original synthetic AV clips."""

import argparse
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import resource
import subprocess
import sys
import tempfile

from .decision_journal import DecisionJournal, ReviewerRole
from .lineage import RevisionKey, SourceKind, SourceRevision
from .media_eval import ReferenceCue, ReferenceHit, score
from .media_local import private_root
from .media_pipeline import Intake, MediaLibrary, Scope
from .media_types import (
    Asset, Collection, Frame, Hosting, Metadata, PCM, Point, Span, Speech, Track, TrackKind,
    Visual, VisualKind, canonical,
)
from .rights import Consent, MediaKind, MediaRevision, RightsGrant, Use

SPOKEN = b"fixture-media:generated-voice-mock:v1"
SILENT = b"fixture-media:silent-frames-mock:v1"
NO_TRACK = b"fixture-media:no-audio-track-mock:v1"
DATE = datetime(2026, 6, 1, tzinfo=timezone.utc)
SCOPE = Scope("fixture-media-assessment")
REVIEWER = "fixture-rights-editor"
PHRASE = "NDI genlock. Optical flow."


class MockDecoder:
    def probe(self, raw: bytes) -> Metadata:
        if raw not in {SPOKEN, SILENT, NO_TRACK}:
            raise ValueError("unknown_synthetic_bytes")
        tracks: tuple[Track, ...] = (Track(0, TrackKind.VIDEO, "fixture", Fraction(1, 1000), 2000, 3000, 4, 4),)
        if raw != NO_TRACK:
            tracks += (Track(1, TrackKind.AUDIO, "fixture", Fraction(1, 16000), 32000, 48000, sample_rate=16000),)
        return Metadata("synthetic_fixture", Fraction(3), Fraction(2), tracks)

    def frames(self, raw: bytes, metadata: Metadata, limit: int) -> tuple[Frame, ...]:
        frames = []
        for ordinal in range(min(limit, 3)):
            rgb = bytes((255, 0, 0) if ordinal < 1 else (0, 0, 255)) * 16
            frames.append(Frame(Point(0, ordinal, 2000 + ordinal * 1000, Fraction(1, 1000), Fraction(ordinal)), 4, 4, rgb))
        return tuple(frames)

    def audio(self, raw: bytes, metadata: Metadata) -> PCM | None:
        if raw == NO_TRACK:
            return None
        samples = bytearray(96_000)
        if raw == SPOKEN:
            for start, end in ((3200, 15680), (32640, 44800)):
                samples[start * 2:end * 2] = b"\x00\x10\x00\xf0" * ((end - start) // 2)
        return PCM(1, Fraction(0), 16000, bytes(samples))


class MockWhisper:
    label = "deterministic-whisper-mock"

    def __init__(self) -> None:
        self.calls = 0

    def transcribe(self, audio: PCM) -> tuple[Speech, ...]:
        self.calls += 1
        return Speech(3840, 15040, "ND eye gen lock", 1), Speech(32640, 44160, "Optical flow", None)


class MockVision:
    label = "deterministic-vision-mock"

    def observe(self, frame: Frame) -> tuple[Visual, ...]:
        color = "red" if frame.rgb[0] else "blue"
        return (Visual(VisualKind.VISIBLE, color, (0, 0, 4, 4)),)


def fixture_asset(raw: bytes, name: str = "spoken", *, collection: Collection = Collection.MAG_EDITORIAL,
                  hosting: Hosting = Hosting.LOCAL, scope: Scope = SCOPE) -> Asset:
    return Asset(RevisionKey("media-fixture", name, "r1"), RevisionKey("fixture-component", name, "r1"), sha256(raw).hexdigest(),
                 collection, hosting, scope.purpose, "https://links.example.invalid/fixture" if hosting is Hosting.EXTERNAL else None)


def admit_fixture(journal: DecisionJournal, asset: Asset, uses: frozenset[Use], scope: Scope = SCOPE) -> None:
    if asset.source.namespace != "media-fixture" or asset.snapshot_sha256 not in {sha256(raw).hexdigest() for raw in (SPOKEN, SILENT, NO_TRACK)}:
        raise ValueError("only_generated_mock_assets_can_use_fixture_approval")
    journal.add_source(SourceRevision(
        asset.source, f"urn:vjsmag:synthetic:{asset.source.identifier}", SourceKind.REPRODUCED_TEST,
        "synthetic fixture curator", asset.snapshot_sha256, "en",
    ), reviewer=REVIEWER)
    journal.add_media(MediaRevision(
        asset.component, asset.source, MediaKind.RECORDING, ("synthetic creator",), ("synthetic holder",), synthetic=True,
    ), reviewer=REVIEWER)
    for use in sorted(uses):
        journal.add_grant(RightsGrant(
            f"{asset.component.identifier}-{use}", asset.component, "synthetic holder", scope.request(asset, use).scope,
            Consent.ALLOW, DATE - timedelta(days=1), DATE + timedelta(days=1), "fixture-only rights", "synthetic approval",
        ), reviewer=REVIEWER)


def report(root: Path, multimodal: bool) -> dict:
    root = private_root(root)
    spoken, silent = fixture_asset(SPOKEN), fixture_asset(SILENT, "silent")
    for item, blob in ((spoken, SPOKEN), (silent, SILENT)):
        with (root / item.source.identifier).open("xb") as stream:
            stream.write(blob)
    roles = {REVIEWER: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS})}
    with DecisionJournal(root, reviewers=roles, clock=lambda: DATE) as journal:
        for item in (spoken, silent):
            admit_fixture(journal, item, frozenset({Use.VIEW, Use.DECODE, Use.TRANSCRIBE, Use.ANALYZE, Use.INDEX, Use.QUOTE}))
        asr = MockWhisper()
        pipeline = MediaLibrary(root, journal, (Intake(spoken, "spoken"), Intake(silent, "silent")),
                                MockDecoder(), asr=asr, vision=MockVision())
        timeline = pipeline.process(spoken.id, SCOPE, transcribe=True, frame_limit=3 if multimodal else 0, index=True)
        other = pipeline.process(silent.id, SCOPE, transcribe=True, frame_limit=3 if multimodal else 0)
        judged = (
            ReferenceCue(Span(Fraction(1, 5), Fraction(1)), "NDI genlock"),
            ReferenceCue(Span(Fraction(2), Fraction(14, 5)), "Optical flow"),
        )
        frame = Point(0, 1, 3000, Fraction(1, 1000), Fraction(1))
        references = (
            (pipeline.search(SCOPE, "optical flow"), ReferenceHit(spoken.source, spoken.snapshot_sha256, Fraction(5, 2), 1)),
            (pipeline.search(SCOPE, "blue", limit=1), ReferenceHit(spoken.source, spoken.snapshot_sha256, Fraction(1), 0, frame)),
        )
        metrics = score(timeline, judged, ("NDI", "genlock", "optical flow"), (Fraction(0), Fraction(1)),
                        frozenset({(0, "red"), (1, "blue"), (2, "blue")}), references)
        return {"mode": "multimodal_mock" if multimodal else "text_only_mock", "synthetic": True,
                "speaker_identification": False, "silent_speech_cues": sum(bool(item.original) for item in other.audio),
                "asr_invocations": asr.calls, "sampled_frames": len(timeline.positions), "score": asdict(metrics)}


def generate(root: Path) -> None:
    """Create only the built-in synthetic scenes and original spoken phrase."""
    root = private_root(root)
    for filename, audio_args in (
        ("spoken.mkv", ("-f", "lavfi", "-i", f"flite=text='{PHRASE}':voice=slt")),
        ("silent.mkv", ("-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono")),
        ("no-audio.mkv", ()),
    ):
        tail = ("-map", "2:a", "-af", "apad", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le") if audio_args else ()
        subprocess.run((
            "/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-n",
            "-f", "lavfi", "-i", "color=c=red:s=96x96:r=8:d=1",
            "-f", "lavfi", "-i", "color=c=blue:s=96x96:r=8:d=2", *audio_args,
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", *tail,
            "-t", "3", "-c:v", "ffv1", "-threads", "1", "-fflags", "+bitexact", "-map_metadata", "-1", str(root / filename),
        ), check=True, timeout=15, stdin=subprocess.DEVNULL, env={})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vjsmag.media_fixtures")
    commands = parser.add_subparsers(dest="command", required=True)
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("mode", choices=("text", "multimodal"))
    evaluate.add_argument("--memory", action="store_true")
    build = commands.add_parser("generate")
    build.add_argument("private_directory", type=Path)
    args = parser.parse_args(argv)
    if args.command == "generate":
        generate(args.private_directory)
    else:
        with tempfile.TemporaryDirectory() as work:
            result = report(Path(work), args.mode == "multimodal")
        if args.memory:
            result["process_peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
                1024 if sys.platform == "linux" else 1
            )
        print(canonical(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
