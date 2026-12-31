from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import socket
import struct
from tempfile import TemporaryDirectory
from threading import Thread

import pytest

from vjsmag.composition_analysis import analyze
from vjsmag.composition_benchmark import BLACK, WHITE, MockVision, box, evaluate, fixtures, grid
from vjsmag.composition_features import measure, sample
from vjsmag.composition_local import Asset, inspect_asset
from vjsmag.composition_types import Context, Frame, Point, PROFILE, Raster, read_ppm, write_ppm
from vjsmag.composition_vision import LocalVision
from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.lineage import RevisionKey, SourceKind, SourceRevision
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsScope, Use
from vjsmag.workstation import main
from vjsmag.workstation_files import atomic_write, config, encode, private_file
from vjsmag.workstation_store import initialize


SETTINGS = {"schema": 1, "profile": "linux-cpu", "operator": "reviewer",
            "reviewers": {"reviewer": ["evidence", "rights"]}, "purpose": "private-review",
            "territory": "CA", "article": None, "status_port": 8765}
ROLES = {"reviewer": frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS})}
NOW = datetime(2026, 9, 20, tzinfo=timezone.utc)


def key(label, revision="r1"):
    return RevisionKey("synthetic-composition", label, revision)


def private_bytes(path: Path, raw: bytes) -> str:
    path.write_bytes(raw)
    path.chmod(0o600)
    return sha256(raw).hexdigest()


def approve(journal, path, digest, *, label="frame", uses=(Use.VIEW, Use.DECODE, Use.ANALYZE),
            now=NOW, kind=MediaKind.ARTWORK, purpose="private-review"):
    source = SourceRevision(key("source-" + label), "urn:fixture:" + label, SourceKind.ARTIST,
                            "Synthetic fixture", digest, "en")
    component = MediaRevision(key("component-" + label), source.key, kind, (), ("fixture-holder",), synthetic=True)
    journal.add_source(source, reviewer="reviewer")
    journal.add_media(component, reviewer="reviewer")
    for use in uses:
        journal.add_grant(RightsGrant(f"{label}-{use}", component.key, "fixture-holder",
                                      RightsScope(use, "CA", "visual-composition", purpose),
                                      Consent.ALLOW, now - timedelta(days=1), now + timedelta(days=1),
                                      "Synthetic fixture grant", "urn:fixture:rights"), reviewer="reviewer")
    return Asset(source.key, component.key, digest, path, Context.VJ_FRAME)


def test_ppm_exact_length_pixel_bytes_shape_identity_and_numeric_sample():
    codes = b"\x0a\x20\xff\xff\x00\x00"
    frame = Raster(2, 1, codes)
    assert read_ppm(write_ppm(frame)) == frame
    assert frame.digest != Raster(1, 2, codes).digest
    for bad in (b"P5\n2 1\n255\n" + codes, write_ppm(frame) + b"x", write_ppm(frame)[:-1],
                b"P6\n5000 4000\n255\n" + codes, b"P6\n2 1\n1023\n" + codes):
        with pytest.raises(ValueError):
            read_ppm(bad)
    big = grid(lambda x, y: WHITE if x >= 128 else BLACK, 256, 96)
    reduced = sample(big)
    assert (reduced.width, reduced.height) == (128, 48)
    metrics = {m.id: m for m in measure(big).metrics}
    assert metrics["luminance_p05_p95"].value == 1
    assert metrics["left_activity"].value < .02
    region = metrics["peak_tile_share"].region
    assert region is not None and 0 <= region.x0 < region.x1 <= 256


def test_single_frame_does_not_assert_movement_and_layers_remain_interpretive():
    frame = next(case.image for case in fixtures() if case.name == "nested_planes")
    report = analyze((Frame(frame),), Context.INSTALLATION)
    entry, = report["frames"]
    assert report["transitions"] == [] and report["temporal_status"] == "single_frame_motion_unobserved"
    assert entry["vision"]["status"] == "NOT EXECUTED"
    assert any(item["cue"] == "nested_layering" and item["level"] == "interpretation_requires_human_review"
               and "could" in item["text"] for item in entry["interpretations"])
    assert not any(item["dimension"] == "depth" for item in entry["observations"])


def test_mismatched_point_stream_size_and_order_abstain():
    frame = box(4)
    point = Point(0, 3, 10, Fraction(1, 24))
    for other in (Point(1, 4, 11, Fraction(1, 24)), Point(0, 4, 9, Fraction(1, 24)),
                  Point(0, 4, 11, Fraction(1, 25))):
        with pytest.raises(ValueError, match="invalid_composition_sequence"):
            analyze((Frame(frame, point), Frame(frame, other)), Context.MOTION_GRAPHICS)
    with pytest.raises(ValueError, match="invalid_composition_sequence"):
        analyze((Frame(frame, point), Frame(grid(lambda x, y: BLACK, 16, 16),
                                          replace(point, ordinal=8, pts=15))), Context.MOTION_GRAPHICS)


def test_deterministic_composition_and_mock_guard_scorecard():
    report = evaluate()
    assert report["still_passed"] == report["still_total"] == 18
    assert report["temporal"]["passed"]
    assert report["mock_vision_passed"] == report["mock_vision_total"] == 9
    for item in report["rubric"]:
        assert {"pass", "fail", "criterion"} == set(item)
    with pytest.raises(ValueError, match="vision_gate_required"):
        analyze((Frame(box(4)),), Context.VJ_FRAME, vision=MockVision("grounded"))


def test_rights_and_exact_snapshot_checked_before_file_read(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    path = tmp_path / "frame.ppm"
    digest = private_bytes(path, write_ppm(box(4)))
    with DecisionJournal(tmp_path / "journal", reviewers=ROLES, clock=lambda: NOW) as journal:
        view_only = approve(journal, path, digest, label="view", uses=(Use.VIEW,))
        granted = approve(journal, path, digest, label="full")
        wrong_scope = approve(journal, path, digest, label="scope", purpose="other")
        wrong_kind = approve(journal, path, digest, label="music", kind=MediaKind.MUSIC)
        from vjsmag import composition_local

        def unopened(*_):
            raise AssertionError("an unauthorized asset was opened")

        monkeypatch.setattr(composition_local, "_bytes", unopened)
        for asset, options in ((view_only, {}), (wrong_scope, {}), (wrong_kind, {}),
                               (replace(granted, snapshot_sha256="b" * 64), {}),
                               (replace(granted, component=view_only.component), {}),
                               (granted, {"vision": MockVision("grounded")})):
            with pytest.raises(PermissionError, match="composition_rights_required"):
                inspect_asset(journal, config(SETTINGS), asset, tmp_path / "report.json", **options)
        assert not (tmp_path / "report.json").exists()


def test_expiry_tamper_and_source_withdrawal_block_reports(tmp_path):
    tmp_path.chmod(0o700)
    path = tmp_path / "frame.ppm"
    digest = private_bytes(path, write_ppm(box(4)))
    with DecisionJournal(tmp_path / "journal", reviewers=ROLES, clock=lambda: NOW) as journal:
        asset = approve(journal, path, digest)
        expired = approve(journal, path, digest, label="expired", now=NOW - timedelta(days=2))
        with pytest.raises(PermissionError):
            inspect_asset(journal, config(SETTINGS), expired, tmp_path / "expired.json")
        private_bytes(path, write_ppm(box(39, x1=60)))
        with pytest.raises(ValueError, match="composition_snapshot_mismatch"):
            inspect_asset(journal, config(SETTINGS), asset, tmp_path / "tampered.json")
        private_bytes(path, write_ppm(box(4)))
        journal.withdraw_source(asset.source, reviewer="reviewer", reason="Synthetic withdrawal")
        with pytest.raises(PermissionError):
            inspect_asset(journal, config(SETTINGS), asset, tmp_path / "withdrawn.json")
    assert not any(tmp_path.glob("*.json"))


def test_model_revocation_during_call_withholds_all_output(tmp_path):
    tmp_path.chmod(0o700)
    frame = next(case.image for case in fixtures() if case.name == "nested_planes")
    path = tmp_path / "frame.ppm"
    digest = private_bytes(path, write_ppm(frame))
    with DecisionJournal(tmp_path / "journal", reviewers=ROLES, clock=lambda: NOW) as journal:
        asset = approve(journal, path, digest, uses=(Use.VIEW, Use.DECODE, Use.ANALYZE, Use.VISION))

        approved = inspect_asset(journal, config(SETTINGS), asset, tmp_path / "review.json", vision=MockVision("grounded"))
        assert approved["model_candidates"] == 1 and approved["vision_statuses"] == ["awaiting_human_review"]

        class Revokes(MockVision):
            def suggest(self, sample, frame_digest, cues):
                journal.withdraw_grant("frame-vision", reviewer="reviewer", reason="Synthetic revocation")
                return super().suggest(sample, frame_digest, cues)

        with pytest.raises(PermissionError, match="composition_rights_required"):
            inspect_asset(journal, config(SETTINGS), asset, tmp_path / "denied.json", vision=Revokes("grounded"))
    assert not (tmp_path / "denied.json").exists()


def test_manifest_commits_attachment_and_coordinates_and_rejects_traversal(tmp_path):
    tmp_path.chmod(0o700)
    left = private_bytes(tmp_path / "left.ppm", write_ppm(box(4)))
    right = private_bytes(tmp_path / "right.ppm", write_ppm(box(39, x1=60)))
    frames = [{"file": name + ".ppm", "sha256": digest, "stream": 2, "ordinal": 10 + i, "pts": 20 + i,
               "time_base": "1/25"} for i, (name, digest) in enumerate((("left", left), ("right", right)))]
    path = tmp_path / "packet.json"
    manifest = {"schema": 1, "profile": PROFILE, "frames": frames}
    digest = private_bytes(path, encode(manifest))
    with DecisionJournal(tmp_path / "journal", reviewers=ROLES, clock=lambda: NOW) as journal:
        asset = approve(journal, path, digest, kind=MediaKind.FOOTAGE)
        result = inspect_asset(journal, config(SETTINGS), asset, tmp_path / "report.json")
        assert result["frames"] == 2
        report = json.loads((tmp_path / "report.json").read_bytes())
        assert [row["attachment_sha256"] for row in report["frames"]] == [left, right]
        assert report["frames"][0]["point"]["stream"] == 2 and report["transitions"][0]["interval_seconds"] == "1/25"
        assert report["transitions"][0]["from_frame_sha256"] == report["frames"][0]["frame_sha256"]
        assert report["source_snapshot_sha256"] == digest
        assert "left.ppm" not in repr(report)
        private_bytes(tmp_path / "right.ppm", write_ppm(box(5)))
        with pytest.raises(ValueError, match="composition_snapshot_mismatch"):
            inspect_asset(journal, config(SETTINGS), asset, tmp_path / "tampered.json")
        frames[0]["file"] = "../left.ppm"
        traversal = approve(journal, path, private_bytes(path, encode(manifest)), label="traversal")
        with pytest.raises(ValueError, match="invalid_composition_attachment"):
            inspect_asset(journal, config(SETTINGS), traversal, tmp_path / "traversal.json")


@pytest.mark.parametrize("wrong_model", (False, True))
def test_local_socket_worker_protocol_and_model_identity(wrong_model):
    frame = next(case.image for case in fixtures() if case.name == "nested_planes")
    model_sha = "b" * 64
    with TemporaryDirectory(prefix="composition-socket-") as directory, socket.socket(socket.AF_UNIX) as server:
        endpoint = Path(directory) / "worker.sock"
        server.bind(str(endpoint))
        endpoint.chmod(0o600)
        server.listen(1)
        requests = []
        def serve():
            conn, _ = server.accept()
            with conn, conn.makefile("rb") as stream:
                size, = struct.unpack("!I", stream.read(4))
                payload = json.loads(stream.read(size))
                requests.append(payload)
                cues = {row["cue"]: row["evidence"] for row in payload["cues"]}
                answer = {"frame_sha256": payload["frame_sha256"],
                          "model_sha256": "c" * 64 if wrong_model else model_sha,
                          "suggestions": [{"cue": "nested_layering", "evidence": cues["nested_layering"]}]}
                body = encode(answer)
                conn.sendall(struct.pack("!I", len(body)) + body)
        worker = Thread(target=serve, daemon=True)
        worker.start()
        report = analyze((Frame(frame),), Context.INSTALLATION, vision=LocalVision(endpoint, model_sha),
                         authorize=lambda: None)
        worker.join(timeout=2)
        assert not worker.is_alive() and requests[0]["task"] == "composition_cues"
        if wrong_model:
            assert report["frames"][0]["vision"]["status"] == "model_unavailable_or_invalid"
        else:
            assert report["frames"][0]["vision"]["suggestions"][0]["cue"] == "nested_layering"
        assert "source" not in requests[0] and "point" not in requests[0]
        endpoint.chmod(0o666)
        rejected = analyze((Frame(frame),), Context.INSTALLATION, vision=LocalVision(endpoint, model_sha),
                           authorize=lambda: None)
        assert rejected["frames"][0]["vision"]["status"] == "model_unavailable_or_invalid"


def test_workstation_command_private_output_and_no_image_content_in_stdout(tmp_path, capsys):
    tmp_path.chmod(0o700)
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    initialize(root, SETTINGS)
    path = tmp_path / "private-frame.ppm"
    digest = private_bytes(path, write_ppm(box(4)))
    with DecisionJournal(root / "journal", reviewers=ROLES) as journal:
        asset = approve(journal, path, digest, now=datetime.now(timezone.utc))
    request = tmp_path / "request.json"
    output = tmp_path / "report.json"
    atomic_write(request, {"source": asdict(asset.source), "component": asdict(asset.component),
                           "snapshot_sha256": digest, "profile": PROFILE, "context": "projection_artwork", "path": str(path)})
    assert main(["--root", str(root), "composition", "--request", str(request), "--output", str(output)]) == 0
    printed = capsys.readouterr().out
    assert path.name not in printed and digest not in printed
    assert private_file(output) == output
    report = json.loads(output.read_bytes())
    assert report["context"] == "projection_artwork" and report["review_status"] == "human_review_required"
