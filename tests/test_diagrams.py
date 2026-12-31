from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib.util import find_spec
import json
from pathlib import Path

import pytest

from vjsmag import diagram_local
from vjsmag.composition_types import PROFILE, Raster, write_ppm
from vjsmag.decision_journal import Citation, DecisionJournal, EvidenceBinding, WorkstationEvidence
from vjsmag.diagram_analysis import Observed, diagnostics
from vjsmag.diagram_benchmark import evaluate
from vjsmag.diagram_ocr import parse_tsv
from vjsmag.diagram_types import Contact, Node, Rect, Side, Stroke
from vjsmag.diagram_validation import Terminal, validate_strokes
from vjsmag.diagram_vision import validate_flags
from vjsmag.lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord, Finding,
    Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsScope, Use
from vjsmag.signal_types import Connector, Direction, Essence, Protocol, Transport
from vjsmag.workstation import main
from vjsmag.workstation_files import atomic_write, config
from vjsmag.workstation_store import initialize


SETTINGS = {"schema": 1, "profile": "linux-cpu", "operator": "reviewer",
            "reviewers": {"reviewer": ["evidence", "rights"]}, "purpose": "private-review",
            "territory": "CA", "article": None, "status_port": 8765}
CONFIG = config(SETTINGS)
REVIEWER = CONFIG.operator
TSV = b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
LOCATOR = Locator(LocatorKind.HEADING, "Ports", 0, 4)
TX = Terminal("TX100", "Synthetic TX100", "1.2", "Output 1", Direction.OUT, Protocol.HDMI, "2.0",
              Essence.VIDEO, Connector.HDMI, Transport.TMDS, "a" * 64)
RX = Terminal("RX200", "Synthetic RX200", "1.8", "Input 1", Direction.IN, Protocol.HDMI, "2.0",
              Essence.VIDEO, Connector.HDMI, Transport.TMDS, "b" * 64)
NODES = (Node("a", Rect(4, 10, 22, 38), TX.visible_label, (Rect(6, 12, 21, 33),), "local_ocr_candidate", 95),
         Node("b", Rect(42, 10, 60, 38), RX.visible_label, (Rect(44, 12, 59, 33),), "local_ocr_candidate", 96))
WIRE = Stroke("wire", Rect(22, 20, 42, 29),
              (Contact("a", Side.RIGHT, (22, 24), Rect(22, 23, 23, 26)),
               Contact("b", Side.LEFT, (41, 24), Rect(41, 23, 42, 26))),
              ((22, 24), (41, 24)), "a", "b", Rect(34, 20, 42, 29), "visible_directed_candidate")
OBSERVED = Observed(NODES, (WIRE,), "executed")


def key(identifier):
    return RevisionKey("synthetic-diagram", identifier, "r1")


def reviewed_record(terminal, authority=SourceKind.MANUFACTURER):
    citation = Citation("c" * 64, key(terminal.visible_label), "urn:fixture:spec", "d" * 64, LOCATOR, authority)
    return WorkstationEvidence(terminal.binding, key(terminal.visible_label + "-claim"), terminal.firmware,
                               terminal.claim(), "Port", citation)


def verify(sender=TX, receiver=RX, *, records=None, nodes=NODES, strokes=(WIRE,), diagram_source_id=None):
    if records is None:
        records = (reviewed_record(sender), reviewed_record(receiver))
    return validate_strokes(nodes, strokes, (sender, receiver), records, diagram_source_id=diagram_source_id)


def test_tsv_keeps_exact_pixel_rect_and_confidence():
    row = b"5\t1\t1\t2\t3\t1\t10\t20\t30\t12\t94.5\tTX100\n"
    word, = parse_tsv(TSV + row, 80, 60)
    assert (word.region, word.confidence, word.line, word.text) == (Rect(10, 20, 40, 32), 94.5, (1, 2, 3), "TX100")
    for invalid in (row.replace(b"94.5", b"nan"), row.replace(b"\t30\t", b"\t81\t"),
                    row.replace(b"\t12\t", b"\t0\t"), row.replace(b"TX100", b"TX\t100")):
        with pytest.raises(ValueError):
            parse_tsv(TSV + invalid, 80, 60)


@pytest.mark.parametrize(("receiver", "reason"), [
    (replace(RX, direction=Direction.OUT), "visible_arrow_conflicts_with_reviewed_direction"),
    (replace(RX, protocol=Protocol.NDI, connector=Connector.RJ45, transport=Transport.IP), "protocol_mismatch"),
    (replace(RX, revision="2.1"), "revision_interoperability_unconfirmed"),
    (replace(RX, essence=Essence.CONTROL), "protocol_essence_conflict"),
    (replace(RX, connector=Connector.BNC), "unmodeled_connector_or_transport"),
])
def test_reviewed_interface_conflicts_leave_visual_topology_intact(receiver, reason):
    checks = verify(receiver=receiver)
    assert checks[0]["status"] == "conflict"
    assert checks[0]["reason"] == reason
    assert len(checks[0]["citations"]) == 2
    assert WIRE.source == "a" and WIRE.sink == "b"
    assert diagnostics(OBSERVED, checks)[0]["priority"] == 1


def test_specs_need_exact_claim_current_revision_authority_and_unambiguous_contact():
    assert verify()[0]["status"] == "declared_interfaces_consistent"
    fake, other = reviewed_record(TX), reviewed_record(RX)
    bad = [verify(records=records) for records in (
        (fake,), (replace(fake, version="1.1"), other), (replace(fake, statement="A changed port claim"), other),
        (reviewed_record(TX, SourceKind.ARTIST), other),
    )]
    bad.append(verify(diagram_source_id=fake.citation.source.id))
    for label in (None, "TX101", "RX200"):
        bad.append(verify(nodes=(replace(NODES[0], label=label), NODES[1])))
    bad.append(verify(strokes=(WIRE, replace(WIRE, id="loose", contacts=WIRE.contacts[:1], source=None, sink=None))))
    for checks in bad:
        assert checks == [{"stroke": "wire", "status": "insufficient_reviewed_terminal_evidence", "citations": []}]


def test_vision_can_flag_known_geometry_and_cannot_create_graph_or_label():
    flags = validate_flags({"frame_sha256": "digest", "flags": [
        {"id": "wire", "action": "verify_arrow"}, {"id": "a", "action": "verify_label"},
        {"id": "a", "action": "verify_label", "text": "Forged"}, {"id": "invented", "action": "verify_endpoint"},
        {"id": "wire", "action": "verify_arrow"}, {"id": "a", "action": "verify_endpoint"},
    ]}, "digest", OBSERVED)
    assert [(row["id"], row["region"]) for row in flags["flags"]] == [
        ("wire", asdict(WIRE.region)), ("a", asdict(NODES[0].region))]
    assert flags["rejected"] == 4 and "Forged" not in repr(flags)
    assert validate_flags({"frame_sha256": "other", "flags": []}, "digest", OBSERVED)["status"] == "model_response_rejected"


def grant(journal, component, name, scope):
    now = datetime.now(timezone.utc)
    journal.add_grant(RightsGrant(name, component, "fixture-holder", scope, Consent.ALLOW, now - timedelta(days=1),
                                  now + timedelta(days=1), "Synthetic clearance", "urn:fixture:rights"), reviewer=REVIEWER)


def add_asset(journal, root, uses):
    frame = Raster(64, 64, b"\xff" * (64 * 64 * 3))
    raw = write_ppm(frame)
    path = root / "synthetic.ppm"
    path.touch(mode=0o600)
    path.write_bytes(raw)
    digest = sha256(raw).hexdigest()
    source = SourceRevision(key("diagram"), "urn:fixture:diagram", SourceKind.ARTIST, "Synthetic", digest, "en")
    component = MediaRevision(key("raster"), source.key, MediaKind.ARTWORK, (), ("fixture-holder",), synthetic=True)
    journal.add_source(source, reviewer=REVIEWER)
    journal.add_media(component, reviewer=REVIEWER)
    for use in uses:
        grant(journal, component.key, "diagram-" + use, RightsScope(use, "CA", "diagram-review", "private-review"))
    return {"source": asdict(source.key), "component": asdict(component.key), "snapshot_sha256": digest,
            "path": str(path), "kind": "signal_flow", "profile": PROFILE, "terminals": []}


def pin_spec(journal, terminal):
    source = SourceRevision(key(terminal.visible_label), "urn:fixture:" + terminal.visible_label, SourceKind.MANUFACTURER,
                            "Synthetic", "e" * 64, "en", product_version=terminal.firmware)
    component = MediaRevision(key(terminal.visible_label + "-doc"), source.key, MediaKind.PUBLICATION, (), ("fixture-holder",))
    claim = ClaimRevision(key(terminal.visible_label + "-claim"), terminal.claim(), ClaimKind.FACT,
                          ClaimScope.TECHNICAL, product_version=terminal.firmware)
    passage = "Port"
    journal.add_source(source, reviewer=REVIEWER)
    evidence_id = journal.add_evidence(EvidenceRecord(
        EvidenceKey(source.key, "fixture", "reviewer", "test", 1, "port"), LOCATOR, passage), reviewer=REVIEWER)
    journal.add_claim(claim, reviewer=REVIEWER)
    journal.add_review(Review(terminal.visible_label + "-review", claim.key, evidence_id, Finding.SUPPORTS,
                              Confidence.HIGH, "Synthetic validation"), reviewer=REVIEWER)
    journal.add_media(component, reviewer=REVIEWER)
    grant(journal, component.key, terminal.visible_label + "-view", CONFIG.scope(Use.VIEW))
    binding = journal.bind_evidence(EvidenceBinding(claim.key, evidence_id, component.key), reviewer=REVIEWER)
    return replace(terminal, binding=binding)


def test_cli_writes_private_graph_rechecks_current_specs_and_prints_only_counts(tmp_path, monkeypatch, capsys):
    tmp_path.chmod(0o700)
    initialize(tmp_path, SETTINGS)
    monkeypatch.setattr(diagram_local, "observe", lambda _: OBSERVED)
    request, output = tmp_path / "request.json", tmp_path / "output.json"
    with DecisionJournal(tmp_path / "journal", reviewers=CONFIG.reviewers) as journal:
        raw = add_asset(journal, tmp_path, (Use.VIEW, Use.DECODE, Use.ANALYZE))
        raw["terminals"] = [asdict(pin_spec(journal, terminal)) for terminal in (TX, RX)]
    atomic_write(request, raw)
    args = ["--root", str(tmp_path), "diagram", "--request", str(request), "--output"]

    assert main(args + [str(output)]) == 0
    assert TX.visible_label not in capsys.readouterr().out
    result = json.loads(output.read_bytes())
    assert result["interface_validation"][0]["status"] == "declared_interfaces_consistent"
    assert result["strokes"][0]["path"] == [[22, 24], [41, 24]]
    assert result["source_snapshot_sha256"] == raw["snapshot_sha256"]
    assert result["temporal_status"] == "single_raster_feed_state_unobserved"
    assert output.stat().st_mode & 0o777 == 0o600

    with DecisionJournal(tmp_path / "journal", reviewers=CONFIG.reviewers) as journal:
        journal.withdraw_source(key(RX.visible_label), reviewer=REVIEWER, reason="Synthetic withdrawal")
    current = tmp_path / "current.json"
    assert main(args + [str(current)]) == 0
    result = json.loads(current.read_bytes())
    assert result["interface_validation"][0]["status"] == "insufficient_reviewed_terminal_evidence"
    assert result["interface_validation"][0]["citations"] == []


def test_scope_and_expiry_are_checked_before_read_and_revocation_withholds_report(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    with DecisionJournal(tmp_path / "journal", reviewers=CONFIG.reviewers) as journal:
        raw = add_asset(journal, tmp_path, (Use.VIEW, Use.DECODE, Use.ANALYZE, Use.VISION))
        target = tmp_path / "report.json"
        with monkeypatch.context() as denied:
            def opened(*_):
                pytest.fail("the media was opened under the wrong purpose")

            denied.setattr(diagram_local, "_bytes", opened)
            with pytest.raises(PermissionError, match="diagram_review_rights_required"):
                diagram_local.inspect_diagram(journal, replace(CONFIG, purpose="other"), raw, target)
            with monkeypatch.context() as expired:
                expired.setattr(journal, "_clock", lambda: datetime.now(timezone.utc) + timedelta(days=2))
                with pytest.raises(PermissionError, match="diagram_review_rights_required"):
                    diagram_local.inspect_diagram(journal, CONFIG, raw, target)
        monkeypatch.setattr(diagram_local, "observe", lambda _: OBSERVED)

        class Revokes:
            def suggest(self, raster, observed):
                assert observed is OBSERVED
                journal.withdraw_grant("diagram-vision", reviewer=REVIEWER, reason="Synthetic revocation")
                return {"frame_sha256": raster.digest, "flags": [{"id": "wire", "action": "verify_arrow"}]}

        with pytest.raises(PermissionError, match="diagram_review_rights_required"):
            diagram_local.inspect_diagram(journal, CONFIG, raw, target, vision=Revokes())
        assert not target.exists()


@pytest.mark.skipif(
    find_spec("cv2") is None or any(not Path(path).is_file() for path in (
        "/usr/bin/tesseract", "/usr/bin/prlimit", "/usr/share/tesseract-ocr/5/tessdata/eng.traineddata",
        "/usr/share/tesseract-ocr/5/tessdata/configs/tsv")),
    reason="optional native OpenCV and Tesseract diagram profile unavailable",
)
def test_all_generated_diagrams_with_native_ocr():
    result = evaluate()
    assert result["passed"] == result["total"] == 14
    assert result["exact_label_accuracy"] == result["node_recall"] == result["edge_precision"] == result["edge_recall"] == 1
    assert result["correct_abstentions"] == result["abstention_cases"] == 6
    assert result["label_abstentions"] == result["label_abstention_cases"] == 2
