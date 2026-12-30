"""Reproducible audiovisual decisions using enumerated synthetic rigs."""

from dataclasses import replace
from datetime import date
from fractions import Fraction
import unittest

from vjsmag.signal_budget import (
    LatencyStage, Sampling, TimingBasis, bandwidth_budget, frame_delay, latency_budget, packetized, pcm_payload,
    serialization, video_payload,
)
from vjsmag.signal_fixtures import (
    AS_OF, CONTROLLER, FAULTS, FPS, FREE, GENLOCK_PAIR, NDI_RIG, PHYSICAL, PTP, VIDEO, VIDEO_PAIR, _pair, report,
)
from vjsmag.signal_types import (
    Audio, Connector, Data, Essence, PathHop, Protocol, Segment, Transport,
)
from vjsmag.signals import Reference, ReviewedSpecifications, SignalGraph, Specification, SpecificationKind, Verdict

FAULT_ORACLE = {
    "output_to_output": (Verdict.INCOMPATIBLE, "wrong_direction"),
    "input_to_input": (Verdict.INCOMPATIBLE, "wrong_direction"),
    "internal_transfer_crosses_devices": (Verdict.INCOMPATIBLE, "invalid_link_scope"),
    "audio_video_cross": (Verdict.INCOMPATIBLE, "essence_mismatch"),
    "firmware_missing": (Verdict.UNKNOWN, "missing_firmware"),
    "protocol_revision_missing": (Verdict.UNKNOWN, "missing_protocol_revision"),
    "revision_interoperation": (Verdict.UNKNOWN, "revision_interoperability_unconfirmed"),
    "connector_missing": (Verdict.UNKNOWN, "missing_signal_fields"),
    "unknown_transport": (Verdict.UNKNOWN, "unmodeled_connector_or_transport"),
    "cable_missing": (Verdict.UNKNOWN, "link_medium_unconfirmed"),
    "endpoint_uncited": (Verdict.UNKNOWN, "uncited_endpoint"),
    "link_uncited": (Verdict.UNKNOWN, "uncited_link"),
    "converter_uncited": (Verdict.UNKNOWN, "unverified_converter"),
    "rate_5994_to_60": (Verdict.CONVERTER, "frame_rate_mismatch"),
    "refresh_only": (Verdict.CONVERTER, "refresh_mismatch"),
    "raster_differs": (Verdict.CONVERTER, "raster_mismatch"),
    "scan_differs": (Verdict.CONVERTER, "raster_mismatch"),
    "color_differs": (Verdict.CONVERTER, "color_mismatch"),
    "codec_differs": (Verdict.CONVERTER, "codec_mismatch"),
    "container_differs": (Verdict.CONVERTER, "container_mismatch"),
    "sample_rate_differs": (Verdict.CONVERTER, "audio_format_mismatch"),
    "genlock_domain_differs": (Verdict.INCOMPATIBLE, "clock_domain_mismatch"),
    "genlock_rate_differs": (Verdict.INCOMPATIBLE, "clock_rate_mismatch"),
    "genlock_profile_differs": (Verdict.INCOMPATIBLE, "clock_method_or_profile_mismatch"),
    "genlock_reference_missing": (Verdict.UNKNOWN, "missing_clock_detail"),
    "artnet_to_sacn": (Verdict.CONVERTER, "protocol_mismatch"),
    "network_background_unknown": (Verdict.MEASUREMENT, "network_budget_missing"),
    "network_congestion": (Verdict.MEASUREMENT, "network_congestion_hypothesis"),
    "network_wire_rate_unknown": (Verdict.MEASUREMENT, "network_budget_missing"),
    "wire_rating_exceeded": (Verdict.INCOMPATIBLE, "wire_rate_exceeds_rating"),
}


class SignalGraphTests(unittest.TestCase):
    def test_all_30_faults_have_a_cited_basis_and_reversible_checks(self):
        self.assertEqual(len(FAULTS), 30)
        self.assertEqual(set(FAULT_ORACLE), {case.id for case in FAULTS})
        for case in FAULTS:
            with self.subTest(case=case.id):
                data = report(case)
                verdict, reason = FAULT_ORACLE[case.id]
                self.assertEqual(data["decision"]["verdict"], verdict)
                failures = [hop for hop in data["decision"]["hops"] if hop["verdict"] is not Verdict.SUPPORTED]
                self.assertEqual([hop["reason"] for hop in failures], [reason])
                self.assertTrue(failures[0]["check"]["inspect"])
                self.assertIn("read-only", failures[0]["check"]["rollback"])
                self.assertIn(f"hops/{failures[0]['hop']}", failures[0]["inputs"])
                self.assertEqual(len(failures[0]["declaration_sha256"]), 64)

    def test_three_workflows_indicate_each_hop_and_limitations(self):
        physical = report(PHYSICAL)
        self.assertEqual(physical["decision"]["verdict"], Verdict.SUPPORTED)
        self.assertEqual([hop["hop"] for hop in physical["decision"]["hops"]], ["hdmi", "converter", "sdi"])
        self.assertTrue(all(len(item["citations"]) == 3 for item in physical["decision"]["hops"]))
        self.assertEqual(report(CONTROLLER)["decision"]["verdict"], Verdict.SUPPORTED)
        self.assertEqual(report(GENLOCK_PAIR)["decision"]["verdict"], Verdict.SUPPORTED)
        ndi = report(NDI_RIG)["decision"]
        self.assertEqual(ndi["verdict"], Verdict.MEASUREMENT)
        self.assertEqual(ndi["hops"][0]["reason"], "network_performance_unmeasured")
        self.assertEqual(ndi["hops"][0]["budget"]["projected_wire_bit_s"], 160_000_000)
        self.assertEqual(PHYSICAL.graph().lifecycle("bridge"), (None, None))

    def test_epoch_expiry_revocation_and_content_rebinding(self):
        graph = VIDEO_PAIR.graph()
        authority = VIDEO_PAIR.authority(graph)
        self.assertEqual(graph.assess("wire", on=AS_OF).reason, "uncited_endpoint")
        before = date(2026, 5, 31)
        self.assertEqual(graph.assess("wire", on=before, evidence=authority).reason, "uncited_endpoint")
        revoked = authority.citations(graph.port_binding("in"), AS_OF)
        restricted = ReviewedSpecifications(authority.records, revoked)
        self.assertEqual(graph.assess("wire", on=AS_OF, evidence=restricted).reason, "uncited_endpoint")
        expiring = ReviewedSpecifications(replace(record, expires_on=date(2026, 6, 2)) for record in authority.records)
        self.assertEqual(graph.assess("wire", on=date(2026, 6, 2), evidence=expiring).verdict, Verdict.UNKNOWN)
        port_edit = replace(VIDEO_PAIR, ports=tuple(replace(port, format=replace(VIDEO, bit_depth=12))
                                                    for port in VIDEO_PAIR.ports))
        self.assertEqual(port_edit.graph().assess("wire", on=AS_OF, evidence=authority).reason, "uncited_endpoint")
        firmware_edit = replace(VIDEO_PAIR, devices=(VIDEO_PAIR.devices[0], replace(VIDEO_PAIR.devices[1], firmware="2.4")))
        self.assertEqual(firmware_edit.graph().assess("wire", on=AS_OF, evidence=authority).reason, "uncited_endpoint")
        medium_edit = replace(VIDEO_PAIR, hops=(replace(VIDEO_PAIR.hops[0], medium="A different cable"),))
        self.assertEqual(medium_edit.graph().assess("wire", on=AS_OF, evidence=authority).reason, "uncited_link")
        hypothetical = ReviewedSpecifications(replace(record, kind=SpecificationKind.REPORT) for record in authority.records)
        self.assertEqual(graph.assess("wire", on=AS_OF, evidence=hypothetical).verdict, Verdict.UNKNOWN)

    def test_explicit_cited_denial_beats_syntactic_match_and_conflict_abstains(self):
        graph = VIDEO_PAIR.graph()
        authority = VIDEO_PAIR.authority(graph)
        denied = Specification(graph.port_binding("in"),
                               Reference("urn:fixture:alternate-spec", "r4", "Modes/Excluded"),
                               SpecificationKind.STANDARD, AS_OF, supports=False)
        conflict = ReviewedSpecifications((*authority.records, denied))
        result = graph.assess("wire", on=AS_OF, evidence=conflict)
        self.assertEqual((result.verdict, result.reason), (Verdict.UNKNOWN, "conflicting_specifications"))
        self.assertIn(denied.reference, result.citations)
        just_denied = ReviewedSpecifications((denied,))
        self.assertEqual(graph.assess("wire", on=AS_OF, evidence=just_denied).verdict, Verdict.INCOMPATIBLE)

    def test_path_validation_requires_connected_hops_and_real_endpoints(self):
        graph = PHYSICAL.graph()
        with self.assertRaisesRegex(ValueError, "disconnected_signal_path"):
            graph.path(("hdmi", "sdi"), on=AS_OF)
        with self.assertRaisesRegex(ValueError, "unique_path_hops_required"):
            graph.path(("hdmi", "hdmi"), on=AS_OF)
        with self.assertRaisesRegex(ValueError, "unknown_hop_endpoint"):
            SignalGraph(PHYSICAL.devices, PHYSICAL.ports, (PathHop("invalid", "out", "nowhere"),))
        cyclic = PathHop("return", "capture-in", "out")
        graph = SignalGraph(PHYSICAL.devices, PHYSICAL.ports, (*PHYSICAL.hops, cyclic))
        with self.assertRaisesRegex(ValueError, "cyclic_signal_path"):
            graph.path(("hdmi", "converter", "sdi", "return"), on=AS_OF)

        loopback = replace(VIDEO_PAIR, ports=(VIDEO_PAIR.ports[0], replace(VIDEO_PAIR.ports[1], device="source")))
        self.assertEqual(report(loopback)["decision"]["verdict"], Verdict.SUPPORTED)

    def test_all_protocol_families_require_an_explicit_typed_mode(self):
        audio = Audio(48_000, 2, 24, "pcm")
        data = Data("fixture mapping")
        ticker = Data("fixture timecode, drop-frame labels", FPS)
        no_refresh = replace(VIDEO, refresh_hz=None)
        cases = (
            (Protocol.HDMI, Connector.HDMI, Transport.TMDS, Essence.VIDEO, VIDEO, FREE, "fixture"),
            (Protocol.SDI, Connector.BNC, Transport.SDI_COAX, Essence.VIDEO, no_refresh, FREE, "fixture"),
            (Protocol.DISPLAYPORT, Connector.DISPLAYPORT, Transport.DP_MAIN_LINK, Essence.VIDEO, VIDEO, FREE, "fixture"),
            (Protocol.NDI, Connector.RJ45, Transport.IP, Essence.VIDEO, no_refresh, FREE, "fixture-hx"),
            (Protocol.ST2110, Connector.SFP, Transport.IP, Essence.VIDEO, no_refresh, PTP, "2110-20"),
            (Protocol.ST2110, Connector.SFP, Transport.IP, Essence.AUDIO, audio, PTP, "2110-30"),
            (Protocol.ST2110, Connector.SFP, Transport.IP, Essence.ANCILLARY, data, PTP, "2110-40"),
            (Protocol.AES67, Connector.RJ45, Transport.IP, Essence.AUDIO, audio, PTP, "fixture"),
            (Protocol.DANTE, Connector.RJ45, Transport.IP, Essence.AUDIO, audio, PTP, "fixture"),
            (Protocol.MIDI, Connector.DIN5, Transport.MIDI_SERIAL, Essence.CONTROL, data, None, "fixture"),
            (Protocol.OSC, Connector.RJ45, Transport.IP, Essence.CONTROL, data, None, "fixture"),
            (Protocol.LTC, Connector.XLR3, Transport.ANALOG, Essence.TIMECODE, ticker, None, "fixture"),
            (Protocol.MTC, Connector.USB, Transport.USB_MIDI, Essence.TIMECODE, ticker, None, "fixture"),
            (Protocol.PTP, Connector.RJ45, Transport.IP, Essence.SYNC, data, PTP, "fixture"),
            (Protocol.ARTNET, Connector.RJ45, Transport.IP, Essence.CONTROL, data, None, "fixture"),
            (Protocol.SACN, Connector.RJ45, Transport.IP, Essence.CONTROL, data, None, "fixture"),
            (Protocol.DMX, Connector.XLR5, Transport.RS485, Essence.CONTROL, data, None, "fixture"),
            (Protocol.GENLOCK, Connector.BNC, Transport.ANALOG, Essence.SYNC, data, GENLOCK_PAIR.ports[0].clock, "fixture"),
        )
        self.assertEqual({row[0] for row in cases}, set(Protocol))
        for protocol, connector, transport, essence, mode, clock, profile in cases:
            with self.subTest(protocol=protocol, profile=profile):
                rig = _pair(protocol.value, essence, (protocol, connector, transport), mode, clock, profile=profile)
                expected = Verdict.MEASUREMENT if transport is Transport.IP else Verdict.SUPPORTED
                self.assertEqual(report(rig)["decision"]["verdict"], expected)

    def test_ptp_does_not_make_timecode_and_st2110_profile_conflict(self):
        data = Data("fixture labels", FPS)
        rig = _pair("mixed-timecode", Essence.TIMECODE, (Protocol.PTP, Connector.RJ45, Transport.IP), data, PTP)
        self.assertEqual(report(rig)["decision"]["hops"][0]["reason"], "protocol_essence_conflict")
        rig = _pair("profile-conflict", Essence.VIDEO, (Protocol.ST2110, Connector.SFP, Transport.IP),
                    replace(VIDEO, refresh_hz=None), PTP, profile="2110-30")
        self.assertEqual(report(rig)["decision"]["hops"][0]["reason"], "st2110_profile_conflict")

    def test_shared_rate_counts_all_legs_at_same_bottleneck(self):
        segment = Segment("fabric-rx", Fraction(1_000_000_000), Fraction(4, 5), Fraction(500_000_000), False)
        alternate = replace(NDI_RIG.hops[0], id="second", wire_bit_s=Fraction(280_000_000))
        graph = SignalGraph(NDI_RIG.devices, NDI_RIG.ports, (NDI_RIG.hops[0], alternate), (segment,))
        result = graph.assess("wire", on=AS_OF, evidence=NDI_RIG.authority(graph))
        self.assertEqual(result.reason, "network_congestion_hypothesis")
        self.assertEqual(result.budget.projected_wire_bit_s, 900_000_000)
        self.assertEqual(result.budget.remaining_to_target_bit_s, -100_000_000)


class SignalBudgetTests(unittest.TestCase):
    def test_exact_rates_units_and_overhead_from_hand_calculation(self):
        active = video_payload(1920, 1080, FPS, 10, Sampling.YUV_422)
        self.assertEqual(active.value, Fraction(2_488_320_000_000, 1001))
        self.assertEqual(active.unit, "bit/s")
        self.assertNotEqual(active.value, video_payload(1920, 1080, Fraction(60), 10, Sampling.YUV_422).value)
        self.assertEqual(video_payload(2, 2, Fraction(60), 8, Sampling.YUV_420).value, 2880)
        self.assertEqual(pcm_payload(48_000, 2, 24).value, 2_304_000)
        self.assertEqual(packetized(100_000_000, 1200, 78).value, 106_500_000)
        self.assertEqual(serialization(1500, 1_000_000_000), Fraction(12, 1_000_000))
        self.assertEqual(frame_delay(1, FPS), Fraction(1001, 60_000))
        with self.assertRaises(ValueError):
            video_payload(1920, 1080, Fraction(0), 10, Sampling.YUV_422)

    def test_latency_keeps_rated_measured_and_unknown_separate(self):
        stages = (
            LatencyStage("frame", frame_delay(1, FPS), TimingBasis.ESTIMATED, "1 frame"),
            LatencyStage("processor", Fraction(2, 1000), TimingBasis.RATED, "synthetic rating"),
            LatencyStage("capture", Fraction(3, 1000), TimingBasis.MEASURED, "synthetic measurement record"),
        )
        budget = latency_budget(stages, 25)
        self.assertEqual(budget.rated_subtotal_ms, 2)
        self.assertEqual(budget.measured_subtotal_ms, 3)
        self.assertEqual(budget.estimated_subtotal_ms, Fraction(1001, 60))
        self.assertEqual(budget.total_ms, Fraction(1301, 60))
        self.assertEqual(budget.margin_ms, Fraction(199, 60))
        self.assertEqual(budget.interpretation, "planning_estimate")
        unknown = LatencyStage("queuing", None, TimingBasis.ESTIMATED, "no retained measurement")
        self.assertIsNone(latency_budget((*stages, unknown), 25).total_ms)
        self.assertIsNone(latency_budget((*stages, unknown), 25).margin_ms)
        self.assertEqual(latency_budget((stages[2],), 25).interpretation, "sum_of_measured_stages")
        self.assertIsNone(bandwidth_budget((20,), 100, Fraction(4, 5), None).projected_wire_bit_s)

    def test_path_latency_preserves_unknown_hops_and_rejects_foreign_stages(self):
        graph = PHYSICAL.graph()
        converter = LatencyStage("bench result", Fraction(2, 1000), TimingBasis.MEASURED, "synthetic run r1")
        path = ("hdmi", "converter", "sdi")
        scoped = graph.path_latency(path, {"converter": converter}, limit_ms=15)
        self.assertIsNone(scoped.total_ms)
        self.assertEqual(scoped.measured_subtotal_ms, 2)
        self.assertEqual(tuple(stage.label for stage in scoped.stages), ("hdmi", "converter: bench result", "sdi"))
        with self.assertRaisesRegex(ValueError, "latency_stage_outside_path"):
            graph.path_latency(path, {"wire": converter}, limit_ms=15)
