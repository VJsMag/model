from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

import pytest

from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.lineage import RevisionKey, SourceKind, SourceRevision
from vjsmag.motion_analysis import analyze
from vjsmag.motion_benchmark import RATE, _clicks, evaluate, fixtures
from vjsmag.motion_flow import OpenCV, screen_direction
from vjsmag.motion_local import Asset, inspect_asset
from vjsmag.motion_media import IsolationUnavailable, decode
from vjsmag.motion_temporal import rhythm, sync_candidates
from vjsmag.motion_types import Audio, Clip, Point
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsScope, Use
from vjsmag.workstation import main
from vjsmag.workstation_files import atomic_write, config
from vjsmag.workstation_store import initialize

NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)
ROLES = {"reviewer": frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS})}
SETTINGS = {"schema": 1, "profile": "linux-cpu", "operator": "reviewer",
            "reviewers": {"reviewer": ["evidence", "rights"]}, "purpose": "private-review",
            "territory": "CA", "article": None, "status_port": 8765}


def key(label):
    return RevisionKey("synthetic-motion", label, "r1")


def clip(points: tuple[int, ...] = (0, 40)) -> Clip:
    return Clip(0, 16, 16, 16, 16,
                tuple(Point(i, pts, Fraction(1, 1000)) for i, pts in enumerate(points)),
                tuple(bytes([i]) * 256 for i in range(len(points))))


class PipeFixture:
    def __init__(self):
        self.positions = (100, 140, 200)
        self.shape = (16, 16)
        self.audio_second_pts = 120
        self.calls = []

    def __call__(self, argv, raw, cap):
        assert raw == b"synthetic-pipe"
        assert argv[argv.index("-protocol_whitelist") + 1] == "pipe"
        assert argv[argv.index("-i") + 1] == "pipe:0"
        self.calls.append(argv)
        if "-show_streams" in argv:
            return json.dumps({"streams": [
                {"index": 0, "codec_type": "video", "time_base": "1/1000", "codec_name": "ffv1",
                 "width": 16, "height": 16},
                {"index": 1, "codec_type": "audio", "time_base": "1/1000", "codec_name": "pcm_s16le",
                 "sample_rate": "8000", "channels": 1},
            ]}).encode()
        if "-show_frames" in argv:
            if argv[argv.index("-select_streams") + 1] == "0":
                return json.dumps({"frames": [{"pts": pts, "width": self.shape[0], "height": self.shape[1]}
                                              for pts in self.positions]}).encode()
            return json.dumps({"frames": [{"pts": 100, "nb_samples": 160},
                                          {"pts": self.audio_second_pts, "nb_samples": 160}]}).encode()
        return bytes(cap)


def test_native_adapter_passes_exact_pts_and_audio_coordinates():
    stub = PipeFixture()
    decoded = decode(b"synthetic-pipe", audio=True, invoke=stub)
    assert [point.seconds for point in decoded.points] == [Fraction(1, 10), Fraction(7, 50), Fraction(1, 5)]
    assert decoded.audio is not None and decoded.audio.start == Fraction(1, 10)
    assert decoded.audio.rate == 8000 and len(decoded.audio.pcm_s16le) == 640
    assert any("passthrough" in argv and "-noautorotate" in argv for argv in stub.calls)


def test_adapter_rejects_bad_timelines_dimensions_and_pcm():
    stub = PipeFixture()
    stub.positions = (100, 99)
    with pytest.raises(ValueError, match="timeline"):
        decode(b"synthetic-pipe", invoke=stub)
    stub.positions = (100, 140)
    stub.shape = (32, 16)
    with pytest.raises(ValueError, match="dimensions_changed"):
        decode(b"synthetic-pipe", invoke=stub)
    stub.shape = (16, 16)
    stub.audio_second_pts = 125
    with pytest.raises(ValueError, match="discontinuous_motion_audio"):
        decode(b"synthetic-pipe", audio=True, invoke=stub)
    with pytest.raises(ValueError, match="unordered_motion_pts"):
        clip((0, 1))


def test_timing_features_are_explicit_and_never_guess_missing_audio():
    assert rhythm((Fraction(0), Fraction(1, 4), Fraction(1, 2)), "visual")["median_interval_seconds"] == "1/4"
    assert rhythm((Fraction(0), Fraction(1, 4), Fraction(7, 10)), "visual")["status"] == "irregular_sampled_events"
    assert sync_candidates(None, (Point(0, 0, Fraction(1, 25)),), Fraction(1, 25))["status"] == "audio_unavailable"
    assert screen_direction(1., -1.) == "up_right"
    assert screen_direction(0., 1.) == "down"
    events = (5, 10, 15, 20, 25)
    sound = Audio(1, Fraction(0), RATE, _clicks(35, events, Fraction(1, 10)), Fraction(1, RATE))
    picture = tuple(Point(i, frame, Fraction(1, 25)) for i, frame in enumerate(events))
    # Every detected click is near more than one visual event, so no sync conclusion is warranted.
    assert sync_candidates(sound, picture, Fraction(1, 25))["status"] == "ambiguous_or_unpaired_onsets"


def private_bytes(path: Path, raw: bytes) -> str:
    path.write_bytes(raw)
    path.chmod(0o600)
    return sha256(raw).hexdigest()


def approve(journal, path, digest, *, label="clip", uses=(Use.VIEW, Use.DECODE, Use.ANALYZE),
            now=NOW, purpose="private-review"):
    source = SourceRevision(key("source-" + label), "urn:fixture:" + label, SourceKind.ARTIST,
                            "Synthetic fixture", digest, "en")
    component = MediaRevision(key("media-" + label), source.key, MediaKind.FOOTAGE, (), ("fixture-holder",), synthetic=True)
    journal.add_source(source, reviewer="reviewer")
    journal.add_media(component, reviewer="reviewer")
    for use in uses:
        journal.add_grant(RightsGrant(f"{label}-{use}", component.key, "fixture-holder",
                                      RightsScope(use, "CA", "motion-review", purpose), Consent.ALLOW,
                                      now - timedelta(days=1), now + timedelta(days=1),
                                      "Synthetic fixture permission", "urn:fixture:rights"), reviewer="reviewer")
    return Asset(source.key, component.key, digest, path, False)


def test_rights_and_snapshot_precede_media_open(tmp_path, monkeypatch):
    from vjsmag import motion_local

    tmp_path.chmod(0o700)
    path = tmp_path / "clip.nut"
    digest = private_bytes(path, b"synthetic")
    with DecisionJournal(tmp_path / "journal", reviewers=ROLES, clock=lambda: NOW) as journal:
        view_only = approve(journal, path, digest, label="view", uses=(Use.VIEW,))
        good = approve(journal, path, digest)
        expired = approve(journal, path, digest, label="expired", now=NOW - timedelta(days=2))
        other = approve(journal, path, digest, label="different-purpose", purpose="different")
        def never_open(*args, **kwargs):
            raise AssertionError("unauthorized bytes reached intake")
        monkeypatch.setattr(motion_local, "read_private", never_open)
        for asset in (view_only, expired, other, replace(good, component=view_only.component),
                      replace(good, snapshot_sha256="b" * 64)):
            with pytest.raises(PermissionError, match="motion_rights_required"):
                inspect_asset(journal, config(SETTINGS), asset, tmp_path / "denied.json")


def test_revocation_after_decode_never_writes_analysis(tmp_path, monkeypatch):
    from vjsmag import motion_local

    tmp_path.chmod(0o700)
    path = tmp_path / "scene.nut"
    digest = private_bytes(path, b"synthetic")
    monkeypatch.setattr(motion_local, "OpenCV", lambda: object())
    with DecisionJournal(tmp_path / "journal", reviewers=ROLES, clock=lambda: NOW) as journal:
        asset = approve(journal, path, digest)
        def decode_then_revoke(raw, *, audio):
            assert raw == b"synthetic" and not audio
            journal.withdraw_source(asset.source, reviewer="reviewer", reason="Synthetic revocation")
            return clip()
        monkeypatch.setattr(motion_local, "decode", decode_then_revoke)
        with pytest.raises(PermissionError, match="motion_rights_required"):
            inspect_asset(journal, config(SETTINGS), asset, tmp_path / "denied.json")
    assert not (tmp_path / "denied.json").exists()


def test_runtime_cli_reports_missing_namespace_and_keeps_paths_private(tmp_path, monkeypatch, capsys):
    from vjsmag import motion_local

    tmp_path.chmod(0o700)
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    initialize(root, SETTINGS)
    media = tmp_path / "staged.nut"
    digest = private_bytes(media, b"synthetic")
    with DecisionJournal(root / "journal", reviewers=ROLES) as journal:
        asset = approve(journal, media, digest, now=datetime.now(timezone.utc))
    request = tmp_path / "request.json"
    output = tmp_path / "report.json"
    atomic_write(request, {**asdict(asset), "path": str(media)})
    monkeypatch.setattr(motion_local, "OpenCV", lambda: object())

    def unavailable(*args, **kwargs):
        raise IsolationUnavailable("motion_namespace_unavailable")

    monkeypatch.setattr(motion_local, "decode", unavailable)
    args = ["--root", str(root), "motion", "--request", str(request), "--output", str(output)]
    assert main(args) == 4 and not output.exists()
    log = capsys.readouterr().out
    assert log.strip() == '{"status": "motion_namespace_unavailable"}' and str(media) not in log
    monkeypatch.setattr(motion_local, "decode", lambda *args, **kwargs: clip())
    monkeypatch.setattr(motion_local, "analyze", lambda *args, **kwargs:
                        {"transitions": [], "review_status": "human_review_required"})
    assert main(args) == 0
    data = json.loads(output.read_bytes())
    assert data["source_snapshot_sha256"] == digest and "path" not in data


_NATIVE = bool(importlib.util.find_spec("cv2")) and Path("/usr/bin/ffmpeg").is_file() and Path("/usr/bin/ffprobe").is_file()


@pytest.mark.skipif(not _NATIVE, reason="pinned local OpenCV and FFmpeg are optional")
def test_real_synthetic_ffmpeg_and_opencv_benchmark():
    report = evaluate()
    assert report["passed"] == report["total"] == 9
    assert report["fixtures"]["global_translation"]["tracking_p95_error_px"] < .2
    assert report["fixtures"]["flash_cut_sync"]["sync_offset_error_seconds"] < .005
    assert report["fixtures"]["variable_timing"]["exact_timing"]
    assert report["transition_recall"] == report["transition_precision"] == 1.


@pytest.mark.skipif(not _NATIVE, reason="approved local OpenCV is optional")
def test_anonymous_trajectories_never_bridge_sampling_gaps():
    pixels = fixtures()[0].frames[:4]
    point_pts = [0, 40, 440, 480]
    source = Clip(0, 128, 96, 128, 96, tuple(Point(i, pts, Fraction(1, 1000))
                                                      for i, pts in enumerate(point_pts)), pixels)
    data = analyze(source, OpenCV())
    assert data["pairs"][1]["status"] == "sampling_gap"
    assert data["timing"]["gaps"] == 1
    assert all(not (track["points"][0]["frame"] <= 1 < track["points"][-1]["frame"])
               for track in data["trajectories"])
