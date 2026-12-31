from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

import pytest

from vjsmag.av_sync import Match, SoundEvent, VisualEvent, _drift, _presentation, cross_correlate, measure
from vjsmag.av_sync_benchmark import evaluate
from vjsmag.av_sync_reference import Reference, ReferenceKind, compare_reference
from vjsmag.decision_journal import Citation, DecisionJournal, EvidenceBinding, WorkstationEvidence
from vjsmag.lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord, Finding,
    Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from vjsmag.motion_types import Audio, Clip, Point
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsScope, Use
from vjsmag.sound_dsp import Onset
from vjsmag.workstation import main
from vjsmag.workstation_files import atomic_write, config
from vjsmag.workstation_store import initialize


def key(name):
    return RevisionKey("synthetic-av-sync", name, "synthetic-r1")


def test_cross_correlation_recovers_signed_offset_and_abstains_periodic_alias():
    events = tuple(Fraction(t, 100) for t in (12, 72, 131, 197, 271, 352, 433, 502))
    for offset in (Fraction(-7, 100), Fraction(13, 100)):
        audio = tuple(event + offset for event in events)
        result = cross_correlate(events, audio, Fraction(3, 4), Fraction(1, 25))
        assert not result.ambiguous and result.lag == offset
        assert result.score == 1
    repeated = tuple(Fraction(i, 2) for i in range(10))
    result = cross_correlate(repeated, tuple(t + Fraction(1, 20) for t in repeated), Fraction(3, 4), Fraction(1, 25))
    assert result.ambiguous and result.rival_score == .9
    with pytest.raises(ValueError, match="invalid_av_correlation_input"):
        cross_correlate(events, events, Fraction(50), Fraction(1, 25))


def test_frame_identity_uses_pts_gaps_and_rational_timebase():
    points = tuple(Point(i, pts, Fraction(1001, 30000)) for i, pts in enumerate((0, 1, 2, 4, 5)))
    assert _presentation(points[1].seconds - Fraction(1, 1000), points, {3}) == points[0]
    assert _presentation(points[2].seconds, points, {3}) == points[2]
    assert _presentation(3 * points[0].time_base, points, {3}) is None
    assert _presentation(points[-1].seconds, points, {3}) == points[-1]
    assert _presentation(points[-1].seconds + Fraction(1, 100), points, {3}) is None


def test_relative_drift_and_uncertainty_are_distinct():
    audio = Audio(1, Fraction(0), 48000, b"\0\0" * 8000, Fraction(1, 48000))

    def observed(slope):
        return tuple(
            Match(VisualEvent(Point(i, i * 50, Fraction(1, 25)), None, "flash_candidate", Fraction(1, 25)),
                  SoundEvent(Onset(i * 48000, i * 48000, .2, 4), 2 * i + Fraction(1, 10) + 2 * i * slope))
            for i in range(6)
        )

    drifting = _drift(observed(Fraction(3, 250)), audio)
    assert drifting["slope_ppm"] == 12000 and drifting["status"] == "relative_drift_candidate"
    assert drifting["slope_bounds_ppm"][0] > 0
    subtle = _drift(observed(Fraction(1, 1000)), audio)
    assert subtle["slope_ppm"] == 1000 and subtle["status"] == "drift_unresolved_at_sample_resolution"
    assert _drift(observed(Fraction(3, 250))[:3], audio)["status"] == "insufficient_drift_span"


def test_silence_never_produces_sync_estimate():
    points = tuple(Point(i, i * 20, Fraction(1, 25)) for i in range(5))
    events = tuple(VisualEvent(point, None, "flash_candidate", Fraction(1, 25)) for point in points)
    audio = Audio(1, Fraction(0), 8000, bytes(8000 * 8), Fraction(1, 8000))
    silent = measure(audio, events, points)
    assert silent["status"] == "insufficient_onset_pairs" and silent["audio_onsets"] == []
    assert silent["intent"] == "unestablished" and "audio_minus_picture_median_seconds" not in silent
    assert measure(None, events, points)["status"] == "audio_unavailable"


def test_verified_technical_reference_distinguishes_excess_from_frame_uncertainty():
    source = key("asset")
    reference = Reference("a" * 64, ReferenceKind.TECHNICAL, Fraction(0), Fraction(1, 25))
    locator = Locator(LocatorKind.HEADING, "sync budget", 0, 20)
    citation = Citation("b" * 64, key("document"), "urn:fixture:reference", "c" * 64, locator, SourceKind.STANDARD)
    row = WorkstationEvidence(reference.binding, key("budget"), None, reference.reviewed_statement(source),
                              "synthetic conditions", citation)
    for offset, margin, status in (
        ("1/100", "1/100", "within_documented_tolerance"),
        ("1/20", "1/50", "indeterminate_at_sample_resolution"),
        ("1/8", "1/50", "outside_documented_tolerance"),
    ):
        result = {"pairs": [{"audio_minus_picture_seconds": offset, "sample_resolution_bound_seconds": margin}]}
        compare_reference(result, reference, source, row)
        assert result["reference_assessment"]["status"] == status and result["intent"] == "unestablished"


SETTINGS = {"schema": 1, "profile": "linux-cpu", "operator": "reviewer",
            "reviewers": {"reviewer": ["evidence", "rights"]}, "purpose": "private-review",
            "territory": "CA", "article": None, "status_port": 8765}


def test_cli_attaches_documented_intent_and_rechecks_revoked_reference(tmp_path, monkeypatch, capsys):
    from vjsmag import motion_local

    tmp_path.chmod(0o700)
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    initialize(root, SETTINGS)
    raw = b"synthetic authorized input, native decode replaced for this test"
    local = tmp_path / "private.nut"
    local.write_bytes(raw)
    local.chmod(0o600)
    asset = key("asset")
    component = key("clip")
    asset_sha = sha256(raw).hexdigest()
    document = key("artist-cue-sheet")
    page = key("cue-sheet-component")
    statement = Reference("a" * 64, ReferenceKind.ARTISTIC, Fraction(1, 8), Fraction(1, 10)).reviewed_statement(asset)
    now = datetime.now(timezone.utc)
    with DecisionJournal(root / "journal", reviewers=config(SETTINGS).reviewers) as journal:
        journal.add_source(SourceRevision(asset, "urn:fixture:clip", SourceKind.ARTIST, "Synthetic artist",
                                           asset_sha, "en"), reviewer="reviewer")
        journal.add_source(SourceRevision(document, "urn:fixture:cue-sheet", SourceKind.ARTIST, "Synthetic artist",
                                           sha256(statement.encode()).hexdigest(), "en"), reviewer="reviewer")
        for media_key, source, kind, uses, platform in (
            (component, asset, MediaKind.FOOTAGE, (Use.VIEW, Use.DECODE, Use.ANALYZE), "motion-review"),
            (page, document, MediaKind.PUBLICATION, (Use.VIEW,), "local-workstation"),
        ):
            journal.add_media(MediaRevision(media_key, source, kind, (), ("fixture-holder",)), reviewer="reviewer")
            for use in uses:
                journal.add_grant(RightsGrant(f"{media_key.identifier}-{use}", media_key, "fixture-holder",
                                              RightsScope(use, "CA", platform, "private-review"), Consent.ALLOW,
                                              now - timedelta(days=1), now + timedelta(days=1), "Synthetic permission",
                                              "urn:fixture:rights"), reviewer="reviewer")
        claim = ClaimRevision(key("target-claim"), statement, ClaimKind.ARTIST_STATEMENT, ClaimScope.HISTORY)
        journal.add_claim(claim, reviewer="reviewer")
        evidence = journal.add_evidence(EvidenceRecord(
            EvidenceKey(document, "sheet", "editor", "fixture", 1, "cue"),
            Locator(LocatorKind.HEADING, "Cue review", 0, len(statement)), statement,
        ), reviewer="reviewer")
        journal.add_review(Review("cue", claim.key, evidence, Finding.SUPPORTS, Confidence.HIGH,
                                  "Synthetic reviewed cue"), reviewer="reviewer")
        binding = journal.bind_evidence(EvidenceBinding(claim.key, evidence, page), reviewer="reviewer")
    request = tmp_path / "request.json"
    options = tmp_path / "options.json"
    output = tmp_path / "report.json"
    atomic_write(request, {"source": asdict(asset), "component": asdict(component), "snapshot_sha256": asset_sha,
                           "path": str(local), "audio": True})
    target = {"binding": binding, "kind": "artistic", "offset_seconds": "1/8", "tolerance_seconds": "1/10"}
    atomic_write(options, {"max_lag_seconds": "3/4", "nominal_fps": "24000/1001", "reference": target})
    points = (Point(0, 0, Fraction(1, 25)), Point(1, 1, Fraction(1, 25)))
    fake_clip = Clip(0, 16, 16, 16, 16, points, (bytes(256), bytes(256)))
    monkeypatch.setattr(motion_local, "OpenCV", lambda: object())
    monkeypatch.setattr(motion_local, "decode", lambda *_args, **_kwargs: fake_clip)

    def sync_report(*_args):
        return {"status": "timing_candidate", "intent": "unestablished",
                "pairs": [{"audio_minus_picture_seconds": "1/8", "sample_resolution_bound_seconds": "1/25"}]}

    monkeypatch.setattr(motion_local, "analyze_sync", sync_report)
    args = ["--root", str(root), "motion", "--request", str(request), "--sync-only", "--sync-options", str(options)]
    assert main([*args, "--output", str(output)]) == 0
    report = json.loads(output.read_text())
    assert report["intent"] == "documented_artistic_offset"
    assert report["reference_assessment"]["status"] == "within_documented_tolerance"
    assert report["reference_assessment"]["citation"]["evidence_id"] == evidence
    assert str(local) not in capsys.readouterr().out
    wrong = tmp_path / "wrong.json"
    atomic_write(options, {"max_lag_seconds": "3/4", "nominal_fps": None,
                           "reference": {**target, "offset_seconds": "0"}}, replace=True)
    assert main([*args, "--output", str(wrong)]) == 3 and not wrong.exists()
    atomic_write(options, {"max_lag_seconds": "3/4", "nominal_fps": None, "reference": target}, replace=True)

    def revoked_during_analysis(*_args):
        with DecisionJournal(root / "journal", reviewers=config(SETTINGS).reviewers) as journal:
            journal.withdraw_grant("cue-sheet-component-view", reviewer="reviewer", reason="Synthetic withdrawal")
        return sync_report()

    monkeypatch.setattr(motion_local, "analyze_sync", revoked_during_analysis)
    revoked = tmp_path / "revoked.json"
    assert main([*args, "--output", str(revoked)]) == 3 and not revoked.exists()


_NATIVE = bool(importlib.util.find_spec("cv2")) and Path("/usr/bin/ffmpeg").is_file() and Path("/usr/bin/ffprobe").is_file()


@pytest.mark.skipif(not _NATIVE, reason="pinned local OpenCV and FFmpeg are optional")
def test_real_decoded_av_sync_fixtures():
    report = evaluate()
    assert report["passed"] == report["total"] == 9
    assert report["visual_event_precision"] == report["visual_event_recall"] == 1
    cases = report["fixtures"]
    assert cases["vfr_missing_picture_event"]["pts_gaps"] == 1
    assert cases["relative_clock_drift"]["drift_error_ppm"] < 100
    assert cases["silent_audio"]["matched_events"] == 0
    assert cases["periodic_alias"]["status"] == "ambiguous_or_unpaired_onsets"
