import json
from pathlib import Path
import subprocess
import sys

from vjsmag.release_demo import demo


def test_reviewed_main_release_slice():
    report = demo()
    assert report["technical"]["status"] == "extractive_candidate"
    assert report["technical"]["version"] == "2.4.0"
    assert report["technical"]["citation"]["locator"]["anchor"] == "Routing / NDI slate receiver"
    assert report["av_diagnosis"]["verdict"] == "requires_converter"
    assert report["av_diagnosis"]["findings"][0]["reason"] == "frame_rate_mismatch"
    assert report["av_diagnosis"]["findings"][0]["citations"]
    assert report["artist_correction"]["superseded_reason"] == "claim_superseded"
    assert report["artist_correction"]["affected_drafts"] == 1
    assert report["editorial_brief"]["status"] == "proposal_only"
    assert report["editorial_brief"]["evidence_ids"] == report["technical"]["retrieval_citations"]
    assert report["projection"]["status"] == "NOT EXECUTED"
    assert report["smoke_score"]["correct"] == report["smoke_score"]["total"] == 5
    assert report["release_decision"] == "NO-GO"


def test_release_guard_denies_network_and_processes():
    source = Path(__file__).resolve().parents[1] / "src"
    code = """
import socket
import subprocess
import sys
sys.path.insert(0, sys.argv[1])
from vjsmag.release_guard import install_offline_guard
install_offline_guard()
for action in (socket.socket, lambda: subprocess.run([sys.executable, "-c", "pass"])):
    try:
        action()
    except PermissionError:
        continue
    raise AssertionError("an external channel was available")
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", code, str(source)], check=True, timeout=10)


def test_cli_is_repeatable_and_blocks_private_transport():
    source = Path(__file__).resolve().parents[1] / "src"
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from vjsmag.release_demo import main; raise SystemExit(main([]))"
    )
    command = [sys.executable, "-I", "-B", "-c", code, str(source)]
    first = subprocess.check_output(command, timeout=10)
    assert first == subprocess.check_output(command, timeout=10)
    controls = json.loads(first)["controls"]
    assert controls["socket_creation_denied"] is True
    assert controls["revoked_locator_removed"] is True
    assert controls["revoked_index_hits"] == 0
    assert controls["revoked_cached_hits"] == "denied"
    assert controls["unknown_version"] == "insufficient_evidence"
    assert controls["unsupported_claim"] == "abstain"
    assert controls["private_runtime"] == "extractive-v1"
    assert controls["hosted"] == "denied"
    assert controls["response_budget"] == "budget_exceeded"
    assert controls["retrieval_limit"] == "rejected"
