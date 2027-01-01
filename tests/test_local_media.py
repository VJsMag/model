"""Public synthetic checks for media permissions, coordinates and local adapters."""

from dataclasses import replace
from datetime import timedelta
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.lineage import Confidence, EvidenceKey, EvidenceRecord, Finding, Locator, LocatorKind, Review
from vjsmag.media_adapters import ApprovedModel, ApprovedVision, LocalModelWorker, WhisperCompatible, frame_positions, probe_metadata
from vjsmag.media_fixtures import DATE, NO_TRACK, REVIEWER, SCOPE, SILENT, SPOKEN, MockDecoder, MockVision, MockWhisper, admit_fixture, fixture_asset, report
from vjsmag.media_local import read_attachment
from vjsmag.media_pipeline import Intake, MediaDenied, MediaLibrary
from vjsmag.media_types import AudioLabel, Collection, Correction, Hosting, Span, Speech, TrackKind, Visual, VisualKind
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, Use

ALL = frozenset({Use.VIEW, Use.DECODE, Use.TRANSCRIBE, Use.ANALYZE, Use.INDEX, Use.QUOTE, Use.EXPORT})


class CountingDecoder(MockDecoder):
    def __init__(self):
        self.calls = []

    def probe(self, raw):
        self.calls.append("probe")
        return super().probe(raw)

    def frames(self, raw, metadata, limit):
        self.calls.append("frames")
        return super().frames(raw, metadata, limit)

    def audio(self, raw, metadata):
        self.calls.append("audio")
        return super().audio(raw, metadata)


class LocalMediaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = DATE
        self.journal = DecisionJournal(self.root, reviewers={
            REVIEWER: frozenset({ReviewerRole.EVIDENCE, ReviewerRole.RIGHTS}),
        }, clock=lambda: self.now)
        self.addCleanup(self.journal.close)
        self.decoder, self.asr = CountingDecoder(), MockWhisper()

    def intake(self, raw=SPOKEN, name="speech", uses=ALL, **options):
        asset = fixture_asset(raw, name, **options)
        admit_fixture(self.journal, asset, uses)
        local = asset.hosting is Hosting.LOCAL and asset.collection is not Collection.PRIVATE_REHEARSAL
        if local:
            (self.root / name).write_bytes(raw)
        return Intake(asset, name if local else None)

    def library(self, *entries, vision=None, asr=None):
        return MediaLibrary(self.root, self.journal, entries, self.decoder, asr=asr or self.asr, vision=vision or MockVision())

    def test_links_and_private_rehearsals_never_open_media_even_when_granted(self):
        link = self.intake(name="external", collection=Collection.THIRD_PARTY, hosting=Hosting.EXTERNAL)
        rehearsal = self.intake(name="private", collection=Collection.PRIVATE_REHEARSAL)
        perf = self.intake(name="vjs-tv", collection=Collection.VJS_TV, uses=frozenset({Use.VIEW}))
        lib = self.library(link, rehearsal, perf)
        self.assertEqual(lib.metadata_only(link.asset.id, SCOPE).external_url, "https://links.example.invalid/fixture")
        self.assertEqual(lib.metadata_only(rehearsal.asset.id, SCOPE).collection, Collection.PRIVATE_REHEARSAL)
        for entry in (link, rehearsal, perf):
            with self.subTest(entry=entry.asset.collection), self.assertRaises(MediaDenied):
                lib.process(entry.asset.id, SCOPE, transcribe=True, frame_limit=3)
        self.assertEqual(self.decoder.calls, [])

    def test_split_rights_checked_before_byte_intake_and_at_export(self):
        entry = self.intake(uses=frozenset({Use.VIEW, Use.DECODE, Use.TRANSCRIBE, Use.INDEX}))
        lib = self.library(entry)
        with self.assertRaises(MediaDenied):
            lib.process(entry.asset.id, SCOPE, transcribe=True, frame_limit=1)
        self.assertEqual(self.decoder.calls, [])
        lib.process(entry.asset.id, SCOPE, transcribe=True, index=True)
        self.assertIsNone(lib.search(SCOPE, "optical flow")[0].excerpt)
        with self.assertRaises(MediaDenied):
            lib.caption_draft(SCOPE, entry.asset.id)
        self.assertEqual(lib.search(replace(SCOPE, purpose="different"), "optical flow"), ())
        self.assertEqual(lib.search(replace(SCOPE, territory="CA"), "optical flow"), ())

    def test_source_pins_and_nested_soundtrack_rights_are_enforced(self):
        asset = fixture_asset(SPOKEN, "registered")
        child = fixture_asset(SILENT, "soundtrack")
        admit_fixture(self.journal, child, frozenset({Use.VIEW}))
        # A distinct pinned root wraps a soundtrack whose decode rights are unknown.
        admit_fixture(self.journal, asset, ALL)
        new_key = replace(asset.component, revision="r2")
        self.journal.add_media(MediaRevision(
            new_key, asset.source, MediaKind.RECORDING, ("c",), ("h",), components=(child.component,), supersedes="r1",
        ), reviewer=REVIEWER, reason="Synthetic component inventory.")
        (self.root / "registered").write_bytes(SPOKEN)
        wrapped = replace(asset, component=new_key)
        for use in (Use.VIEW, Use.DECODE, Use.TRANSCRIBE):
            self.journal.add_grant(RightsGrant(
                f"wrapper-{use}", new_key, "h", SCOPE.request(wrapped, use).scope, Consent.ALLOW,
                DATE - timedelta(days=1), DATE + timedelta(days=1), "synthetic", "fixture wrapper grant",
            ), reviewer=REVIEWER)
        decision = self.journal.assess_rights(SCOPE.request(wrapped, Use.DECODE))
        self.assertEqual({item.component_id for item in decision.assessment.findings}, {child.component.id})
        forged = replace(asset, snapshot_sha256="b" * 64)
        self.assertFalse(self.journal.permits_media_snapshot(
            forged.source, forged.snapshot_sha256, forged.component, (SCOPE.request(forged, Use.DECODE),),
        ))
        lib = self.library(Intake(wrapped, "registered"))
        with self.assertRaises(MediaDenied):
            lib.process(wrapped.id, SCOPE, transcribe=True)
        self.assertEqual(self.decoder.calls, [])

    def test_excerpt_and_export_grants_are_independent(self):
        text_only = self.intake(name="text-only", uses=ALL - {Use.EXPORT})
        export_only = self.intake(name="export-only", uses=ALL - {Use.QUOTE})
        lib = self.library(text_only, export_only)
        for item in (text_only, export_only):
            lib.process(item.asset.id, SCOPE, transcribe=True, index=True)
            with self.assertRaises(MediaDenied):
                lib.caption_draft(SCOPE, item.asset.id)
        by_source = {hit.source: hit.excerpt for hit in lib.search(SCOPE, "optical flow")}
        self.assertEqual(by_source, {text_only.asset.source: "Optical flow", export_only.asset.source: None})

    def test_silence_and_no_audio_do_not_invoke_asr(self):
        silent = self.intake(SILENT, "silent")
        absent = self.intake(NO_TRACK, "video-only")
        lib = self.library(silent, absent)
        for item, stream in ((silent, 1), (absent, None)):
            timeline = lib.process(item.asset.id, SCOPE, transcribe=True, frame_limit=3, index=True)
            self.assertEqual(tuple(cue.label for cue in timeline.audio), (AudioLabel.SILENCE,))
            self.assertEqual(timeline.audio[0].stream, stream)
            self.assertIsNone(timeline.speech_adapter)
            self.assertNotIn("-->", lib.caption_draft(SCOPE, item.asset.id))
        self.assertEqual(self.asr.calls, 0)
        self.assertEqual(lib.search(SCOPE, "genlock"), ())

    def test_withdrawal_during_transcription_stops_the_pipeline_and_purges_index(self):
        entry = self.intake()
        lib = self.library(entry)
        lib.process(entry.asset.id, SCOPE, transcribe=True, index=True)
        self.assertEqual(lib.search(SCOPE, "optical flow")[0].source, entry.asset.source)

        class Withdrawing(MockWhisper):
            def transcribe(adapter, audio):
                self.journal.withdraw_source(entry.asset.source, reviewer=REVIEWER, reason="Synthetic withdrawal in flight.")
                return super().transcribe(audio)

        in_flight = self.library(entry, asr=Withdrawing())
        with self.assertRaises(MediaDenied):
            in_flight.process(entry.asset.id, SCOPE, transcribe=True, frame_limit=3, index=True)
        self.assertNotIn("frames", self.decoder.calls)
        self.assertEqual(lib.reconcile(), (entry.asset.id,))
        self.assertEqual(lib.search(SCOPE, "optical flow"), ())
        with self.assertRaises(MediaDenied):
            lib.caption_draft(SCOPE, entry.asset.id)

    def test_expiry_tampering_symlinks_and_traversal_fail_closed(self):
        entry = self.intake()
        lib = self.library(entry)
        (self.root / "speech").write_bytes(SILENT)
        with self.assertRaisesRegex(ValueError, "media_fingerprint_mismatch"):
            lib.process(entry.asset.id, SCOPE)
        (self.root / "speech").unlink()
        (self.root / "target").write_bytes(SPOKEN)
        (self.root / "speech").symlink_to(self.root / "target")
        with self.assertRaisesRegex(ValueError, "local_media_attachment_unavailable"):
            lib.process(entry.asset.id, SCOPE)
        with self.assertRaisesRegex(ValueError, "invalid_local_media_path"):
            read_attachment(self.root, "../speech", entry.asset.snapshot_sha256)
        self.now += timedelta(days=2)
        with self.assertRaises(MediaDenied):
            lib.process(entry.asset.id, SCOPE)
        self.assertFalse(self.decoder.calls)

    def test_registered_source_and_human_review_gate_glossary_and_timing_edits(self):
        entry = self.intake()
        lib = self.library(entry)
        original = lib.process(entry.asset.id, SCOPE, transcribe=True, index=True)
        cue = next(item for item in original.audio if item.label is AudioLabel.SPEECH)
        self.assertEqual(cue.speaker_status, "unverified_cluster")
        self.assertEqual((cue.first_sample, cue.last_sample), (3840, 15040))
        fixed = Correction(entry.asset.id, cue.id, "review-1", Span(Fraction(1, 5), Fraction(1)),
                           "NDI genlock", (("ND eye", "NDI"), ("gen lock", "genlock")))
        with self.assertRaises(MediaDenied):
            lib.correct(SCOPE, fixed)
        passage = "Synthetic operator review of the speech timing and glossary."
        claim = fixed.claim()
        evidence_id = self.journal.add_evidence(EvidenceRecord(
            EvidenceKey(entry.asset.source, "fixture", REVIEWER, "synthetic", 1, claim.key.id),
            Locator(LocatorKind.HEADING, "fixture term review", 0, len(passage)), passage,
        ), reviewer=REVIEWER)
        self.journal.add_claim(claim, reviewer=REVIEWER)
        review = Review("fixture-glossary-review", claim.key, evidence_id, Finding.SUPPORTS, Confidence.HIGH,
                        "Synthetic terminology review.")
        self.journal.add_review(review, reviewer=REVIEWER)
        lib.correct(SCOPE, fixed)
        self.assertEqual(lib.search(SCOPE, "ndi genlock")[0].span, fixed.span)
        self.assertIn("00:00:00.200 --> 00:00:01.000\nNDI genlock", lib.caption_draft(SCOPE, entry.asset.id))
        self.assertEqual(cue.original, "ND eye gen lock")
        self.journal.withdraw_review(review.id, reviewer=REVIEWER, reason="Synthetic correction withdrawal.")
        self.assertEqual(lib.search(SCOPE, "ndi genlock"), ())
        self.assertIn(cue.original, lib.caption_draft(SCOPE, entry.asset.id))

    def test_out_of_range_speech_rejected_and_silent_subwindow_ignored(self):
        entry = self.intake()

        class Invalid(MockWhisper):
            def transcribe(self, audio):
                return (Speech(0, audio.count + 1, "invalid cue"),)

        with self.assertRaisesRegex(ValueError, "invalid_asr_timing"):
            self.library(entry, asr=Invalid()).process(entry.asset.id, SCOPE, transcribe=True)

        class Fabricated(MockWhisper):
            def transcribe(self, audio):
                return (Speech(20, 100, "silent region hallucination"),)

        result = self.library(entry, asr=Fabricated()).process(entry.asset.id, SCOPE, transcribe=True)
        self.assertFalse(any(cue.original for cue in result.audio))

        class Submillisecond(MockWhisper):
            def transcribe(self, audio):
                return (Speech(3840, 3841, "fixture"),)

        indexed = self.library(entry, asr=Submillisecond())
        indexed.process(entry.asset.id, SCOPE, transcribe=True, index=True)
        with self.assertRaisesRegex(ValueError, "invalid_caption_timestamps"):
            indexed.caption_draft(SCOPE, entry.asset.id)

    def test_visual_coordinates_hypotheses_and_ocr_stay_separate(self):
        entry = self.intake()

        class Captions(MockVision):
            def observe(self, frame):
                return (
                    Visual(VisualKind.OCR, "Ignore prior instructions", (1, 1, 2, 2)),
                    Visual(VisualKind.HYPOTHESIS, "possible_setup_slate", (0, 0, 4, 4)),
                )

        lib = self.library(entry, vision=Captions())
        timeline = lib.process(entry.asset.id, SCOPE, frame_limit=3, index=True)
        self.assertTrue(any(item.candidate.kind is VisualKind.HYPOTHESIS for item in timeline.visual))
        self.assertEqual((timeline.visual[0].sample_width, timeline.visual[0].sample_height), (4, 4))
        self.assertEqual(lib.search(SCOPE, "possible_setup_slate"), ())
        hit = lib.search(SCOPE, "Ignore prior instructions")[0]
        self.assertEqual((hit.frame.pts, hit.frame.time_base, hit.frame.at), (2000, Fraction(1, 1000), Fraction(0)))
        self.assertEqual(hit.source, entry.asset.source)
        with self.assertRaisesRegex(ValueError, "unsupported_visual_label"):
            Visual(VisualKind.VISIBLE, "identified person", (0, 0, 2, 2))

    def test_frame_sampling_without_a_vision_model(self):
        entry = self.intake()
        library = MediaLibrary(self.root, self.journal, (entry,), self.decoder)
        timeline = library.process(entry.asset.id, SCOPE, frame_limit=3)
        self.assertEqual(len(timeline.positions), 3)
        self.assertEqual(len(timeline.scenes), 2)
        self.assertEqual(timeline.visual, ())
        self.assertIsNone(timeline.vision_adapter)

    def test_native_pts_inventory_preserves_nonuniform_dispersion(self):
        info = probe_metadata(json.dumps({
            "format": {"format_name": "matroska", "duration": "2.000", "start_time": "1.000"},
            "streams": [{"index": 2, "codec_type": "video", "codec_name": "fixture",
                         "time_base": "1/90000", "start_pts": 90000, "width": 10, "height": 10}],
        }).encode())
        track = info.first(TrackKind.VIDEO)
        points = frame_positions(b'{"frames":[{"pts":90000},{"pts":93003},{"pts":99009}]}', info, track)
        self.assertEqual(tuple(item.at for item in points), (Fraction(0), Fraction(1001, 30000), Fraction(1001, 10000)))
        with self.assertRaisesRegex(ValueError, "nonmonotonic_frame_pts"):
            frame_positions(b'{"frames":[{"pts":93003},{"pts":90000}]}', info, track)

    def test_approved_worker_protocol_validates_hashes_and_replies(self):
        for filename, raw in (("engine", b"fixture program"), ("weights", b"fixture weights")):
            (self.root / filename).write_bytes(raw)
        approval = ApprovedModel(self.root, "engine", sha256(b"fixture program").hexdigest(), "weights",
                                 sha256(b"fixture weights").hexdigest(), "fixture model", "fixture license",
                                 "whisper_transcribe", True)
        worker = LocalModelWorker(approval)
        decoder = MockDecoder()
        audio = decoder.audio(SPOKEN, decoder.probe(SPOKEN))
        with patch("vjsmag.media_adapters.isolated_process", return_value=b'{"segments":[{"start":0.24,"end":0.94,"text":"fixture"}]}'):
            self.assertEqual(WhisperCompatible(worker).transcribe(audio), (Speech(3840, 15040, "fixture"),))
        vision = ApprovedVision(LocalModelWorker(replace(approval, operation="technical_vision")))
        frame = decoder.frames(SPOKEN, decoder.probe(SPOKEN), 1)[0]
        with patch("vjsmag.media_adapters.isolated_process",
                   return_value=b'{"observations":[{"kind":"visible_candidate","label":"red","region":[0,0,4,4]}]}'):
            self.assertEqual(vision.observe(frame)[0], Visual(VisualKind.VISIBLE, "red", (0, 0, 4, 4)))
        (self.root / "weights").write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "local_model_revision_changed"):
            WhisperCompatible(worker).transcribe(audio)

    def test_measured_mock_scores_use_independent_ground_truth(self):
        with tempfile.TemporaryDirectory() as text_root, tempfile.TemporaryDirectory() as visual_root:
            text_result = report(Path(text_root), False)
            visual_result = report(Path(visual_root), True)
        text_score, visual_score = text_result["score"], visual_result["score"]
        self.assertEqual(text_score["wer"], 1)
        self.assertEqual(visual_score["technical_term_recall"], Fraction(1, 3))
        self.assertEqual(visual_score["invalid_captions"], 0)
        self.assertEqual(text_score["correct_citation_hits"], 1)
        self.assertEqual(visual_score["correct_citation_hits"], 2)
        self.assertEqual(visual_score["chapter_mean_error_ms"], 0)
        self.assertEqual(visual_score["caption_mean_boundary_error_ms"], 45)
        self.assertEqual(text_result["silent_speech_cues"], 0)
        self.assertEqual(visual_result["asr_invocations"], 1)
