from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import workstation_bundle as bundle_tool
from vjsmag.decision_journal import DecisionJournal, EvidenceBinding
from vjsmag.lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceKey, EvidenceRecord, Finding,
    Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from vjsmag.rights import Consent, MediaKind, MediaRevision, RightsGrant, Use
from vjsmag.workstation import main, status_server
from vjsmag.workstation_files import atomic_write, config, file_digest, json_private
from vjsmag.workstation_mlx import _reply
from vjsmag.workstation_runtime import Hardware, plan
from vjsmag.workstation_store import (
    IndexUnavailable, backup, citations, draft_queue, initialize, queue_draft, rebuild, reconcile,
    render_draft, restore, search,
)

SETTINGS = {"schema": 1, "profile": "linux-cpu", "operator": "local-reviewer",
            "reviewers": {"local-reviewer": ["evidence", "rights"]}, "purpose": "internal-editorial",
            "territory": "CA", "article": None, "status_port": 8765}
PASSAGE = "The fictional camera cue uses the STELLAR local reference."


def key(identifier):
    return RevisionKey("synthetic", identifier, "rev-a")


class WorkstationTests(unittest.TestCase):
    def setUp(self):
        session = TemporaryDirectory()
        self.addCleanup(session.cleanup)
        self.folder = Path(session.name)
        self.root = self.folder / "workstation"
        self.root.mkdir(mode=0o700)
        self.settings = config(SETTINGS)
        initialize(self.root, SETTINGS)

    def enroll(self, *, quotes=True):
        reviewer = self.settings.operator
        source = SourceRevision(key("source"), "urn:fixture:reference", SourceKind.OFFICIAL_DOCUMENTATION,
                                "Synthetic team", "a" * 64, "en", product_version="2")
        claim = ClaimRevision(key("claim"), "The STELLAR reference applies to the camera cue.",
                              ClaimKind.FACT, ClaimScope.TECHNICAL, product_version="2")
        evidence = EvidenceRecord(EvidenceKey(source.key, "manifest", "operator", "test", 1, "first"),
                                  Locator(LocatorKind.HEADING, "Cue settings", 13, len(PASSAGE) + 13), PASSAGE)
        component = MediaRevision(key("text"), source.key, MediaKind.PUBLICATION, (), ("synthetic-holder",))
        now = datetime.now(timezone.utc)
        with DecisionJournal(self.root / "journal", reviewers=self.settings.reviewers) as journal:
            journal.add_source(source, reviewer=reviewer)
            evidence_id = journal.add_evidence(evidence, reviewer=reviewer)
            journal.add_claim(claim, reviewer=reviewer)
            journal.add_review(Review("review-a", claim.key, evidence_id, Finding.SUPPORTS, Confidence.HIGH,
                                      "Synthetic validation"), reviewer=reviewer)
            journal.add_media(component, reviewer=reviewer)
            for use in (Use.INDEX, Use.VIEW, Use.QUOTE) if quotes else (Use.INDEX, Use.VIEW):
                journal.add_grant(RightsGrant(f"permit-{use}", component.key, "synthetic-holder", self.settings.scope(use),
                                             Consent.ALLOW, now - timedelta(days=1), now + timedelta(days=1),
                                             "fixture license", "urn:fixture:receipt"), reviewer=reviewer)
            binding = journal.bind_evidence(EvidenceBinding(claim.key, evidence_id, component.key), reviewer=reviewer)
        return source, binding

    def test_interrupted_initialization_and_repeat(self):
        root = self.folder / "retry"
        root.mkdir(mode=0o700)

        def stop_at_commit(path, value, **kwargs):
            if path.name == "config.json":
                raise OSError("interruption")
            atomic_write(path, value, **kwargs)

        with patch("vjsmag.workstation_store.atomic_write", side_effect=stop_at_commit), self.assertRaises(OSError):
            initialize(root, SETTINGS)
        self.assertFalse((root / "config.json").exists())
        initialize(root, SETTINGS)
        initialize(root, SETTINGS)
        self.assertEqual(json_private(root / "catalog.json"), [])
        self.assertTrue((root / "journal/decisions.sqlite3").is_file())

    def test_search_citations_draft_projection_and_revoke(self):
        source, binding = self.enroll()
        self.assertEqual(rebuild(self.root, self.settings, (binding,), save_catalog=True), 1)
        matched = self.folder / "matches.json"
        self.assertEqual(search(self.root, self.settings, "stéllar cue", matched), 1)
        hit, = json_private(matched)
        self.assertNotIn("passage", hit)
        self.assertEqual(hit["citation"]["locator"]["anchor"], "Cue settings")

        self.assertEqual(citations(self.root, self.settings, (binding,), self.folder / "citation.json"), 1)
        draft_id = queue_draft(self.root, self.settings, (binding,))
        self.assertNotIn(PASSAGE, (self.root / "drafts" / (draft_id + ".json")).read_text())
        render_draft(self.root, self.settings, draft_id, self.folder / "draft.json")
        self.assertEqual(json_private(self.folder / "draft.json")["status"], "DRAFT FOR HUMAN REVIEW")

        with DecisionJournal(self.root / "journal", reviewers=self.settings.reviewers) as journal:
            journal.withdraw_source(source.key, reviewer=self.settings.operator, reason="Synthetic withdrawal")
        with self.assertRaises(PermissionError):
            render_draft(self.root, self.settings, draft_id, self.folder / "blocked.json")
        with self.assertRaises(IndexUnavailable):
            search(self.root, self.settings, "stellar", self.folder / "stale.json")
        self.assertEqual(rebuild(self.root, self.settings, (binding,), save_catalog=False), 0)
        self.assertEqual(search(self.root, self.settings, "stellar", self.folder / "empty.json"), 0)

    def test_view_grant_is_not_quote_grant_and_new_ids_are_denied(self):
        _, binding = self.enroll(quotes=False)
        with self.assertRaises(PermissionError):
            rebuild(self.root, self.settings, ("f" * 64,), save_catalog=True)
        rebuild(self.root, self.settings, (binding,), save_catalog=True)
        self.assertEqual(citations(self.root, self.settings, (binding,), self.folder / "view.json"), 1)
        with self.assertRaises(PermissionError):
            queue_draft(self.root, self.settings, (binding,))

    def test_corrupt_index_recovery(self):
        _, binding = self.enroll()
        rebuild(self.root, self.settings, (binding,), save_catalog=True)
        (self.root / "index.sqlite3").write_bytes(b"corrupted")
        with self.assertRaises(IndexUnavailable):
            search(self.root, self.settings, "stellar", self.folder / "bad.json")
        self.assertFalse((self.folder / "bad.json").exists())
        self.assertEqual(rebuild(self.root, self.settings, (binding,), save_catalog=False), 1)
        self.assertEqual(search(self.root, self.settings, "stellar", self.folder / "valid.json"), 1)

    def test_backup_cannot_restore_revoked_permission(self):
        source, binding = self.enroll()
        rebuild(self.root, self.settings, (binding,), save_catalog=True)
        draft = queue_draft(self.root, self.settings, (binding,))
        old = self.folder / "old"
        expected = backup(self.root, old)
        with DecisionJournal(self.root / "journal", reviewers=self.settings.reviewers) as journal:
            journal.withdraw_source(source.key, reviewer=self.settings.operator, reason="Synthetic withdrawal")
        current = self.folder / "current"
        backup(self.root, current)
        target = self.folder / "restored"
        restore(old, target, expected)
        self.assertEqual(draft_queue(target), (draft,))
        with self.assertRaises(PermissionError):
            rebuild(target, self.settings, (binding,), save_catalog=False)
        with self.assertRaises(ValueError):
            reconcile(target, current / "decisions.sqlite3", "f" * 64)
        reconcile(target, current / "decisions.sqlite3", file_digest(current / "decisions.sqlite3"))
        self.assertEqual(rebuild(target, self.settings, (binding,), save_catalog=False), 0)
        self.assertEqual(search(target, self.settings, "stellar", self.folder / "restored-search.json"), 0)
        with self.assertRaises(PermissionError):
            render_draft(target, self.settings, draft, self.folder / "blocked-restore.json")
        (old / "catalog.json").write_text("[]")
        with self.assertRaises(ValueError):
            restore(old, self.folder / "tampered", expected)
        self.assertFalse((self.folder / "tampered").exists())

    def test_pinned_existing_journal_initialization(self):
        _, binding = self.enroll()
        old = self.folder / "existing"
        backup(self.root, old)
        fresh = self.folder / "fresh"
        fresh.mkdir(mode=0o700)
        authority = old / "decisions.sqlite3"
        initialize(fresh, SETTINGS, authority, file_digest(authority))
        self.assertEqual(rebuild(fresh, self.settings, (binding,), save_catalog=True), 1)

    def test_health_is_loopback_only_and_does_not_log_private_query(self):
        with status_server(0, {"fts5": True}) as server:
            self.assertEqual(server.server_address[0], "127.0.0.1")
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                for path, headers, expected in (("/health", {}, 200), ("/health", {"Host": "host.invalid"}, 404),
                                                ("/search?q=fictional-private", {}, 404)):
                    connection.request("GET", path, headers=headers)
                    reply = connection.getresponse()
                    self.assertEqual(reply.status, expected)
                    self.assertNotIn(b"fictional-private", reply.read())
                connection.close()
            finally:
                server.shutdown()
                worker.join()

    def test_runtime_hashes_single_file_low_memory_and_unsafe_host(self):
        models = self.folder / "models"
        models.mkdir(mode=0o700)
        gguf = models / "fixture.gguf"
        gguf.write_bytes(b"GGUF\x03\x00\x00\x00mock")
        gguf.chmod(0o600)
        terms = models / "LICENSE.txt"
        terms.write_text("Synthetic license")
        terms.chmod(0o600)
        executable = self.folder / "pinned-llama"
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o700)
        runtime = {"schema": 1, "backend": "llama.cpp", "directory": str(models),
                   "files": {p.name: file_digest(p) for p in (gguf, terms)},
                   "executable": str(executable), "executable_sha256": file_digest(executable),
                   "license_file": "LICENSE.txt", "license": "synthetic", "quantization": "test",
                   "host": "127.0.0.1", "port": 8766, "context": 8192, "layers": 32, "kv_heads": 8,
                   "head_dim": 128, "cache_bytes": 2}
        host = Hardware("Linux", "x86_64", 16 * 1024**3, 10 * 1024**3, None, ())
        report = plan("linux-cpu", host, runtime)
        self.assertTrue(report.ready)
        self.assertIn("127.0.0.1", report.argv)
        self.assertEqual(report.kv_bytes, 1024**3)
        self.assertEqual(plan("linux-cpu", replace(host, available_bytes=1024**3), runtime).code, "low_memory")
        self.assertEqual(plan("linux-cpu", replace(host, available_bytes=None), runtime).code, "memory_unknown")
        apple = Hardware("Darwin", "arm64", 32 * 1024**3, 10 * 1024**3, True, ())
        self.assertTrue(plan("apple-silicon", apple, runtime).ready)
        gpu = replace(host, nvidia=((16 * 1024**3, 5 * 1024**3),))
        self.assertEqual(plan("linux-nvidia", gpu, runtime).environment["CUDA_VISIBLE_DEVICES"], "0")
        with self.assertRaises(ValueError):
            plan("linux-cpu", host, {**runtime, "host": "0.0.0.0"})
        gguf.unlink()
        with self.assertRaises(ValueError):
            plan("linux-cpu", host, runtime)
        self.assertEqual(main(["--root", str(self.root), "runtime-plan", "--manifest", str(self.folder / "absent")]), 2)

    def test_mlx_context_guard_precedes_mock_generation(self):
        def generate(*_args, **_kwargs):
            return "fictional result"
        mlx = SimpleNamespace(generate=generate)
        tokenizer = SimpleNamespace(apply_chat_template=lambda *_args, **_kwargs: [1, 2, 3])
        payload = {"model": "fixture", "messages": [{"role": "user", "content": "synthetic"}], "max_tokens": 4}
        with self.assertRaisesRegex(ValueError, "context_exceeded"):
            _reply(payload, mlx, object(), tokenizer, 6)
        self.assertEqual(_reply(payload, mlx, object(), tokenizer, 8)["choices"][0]["message"]["content"],
                         "fictional result")

    def test_interrupted_distribution_install_and_tamper(self):
        bundle = self.folder / "bundle"
        bundle.mkdir(mode=0o700)
        wheel = bundle / "vjsmag-0.1.0-py3-none-any.whl"
        wheel.write_bytes(b"synthetic bundle wheel")
        native = bundle / "vjsmag-bounded-text"
        native.write_bytes(b"synthetic native")
        tool = bundle / "workstation_bundle.py"
        tool.write_bytes(b"synthetic tool")
        manifest = bundle / "manifest.json"
        atomic_write(manifest, {"schema": 1, "target": "linux-x86_64", "source_sha": "a" * 40,
                                "files": {item.name: sha256(item.read_bytes()).hexdigest() for item in (wheel, native, tool)},
                                "uv": bundle_tool.UV_VERSION, "rust": bundle_tool.RUST_VERSION,
                                "epoch": int(bundle_tool.EPOCH)})
        digest = file_digest(manifest)
        prefix = self.folder / "install"

        def fake_process(*argv, **_kwargs):
            if argv[:3] == ("uv", "pip", "install"):
                Path(argv[argv.index("--target") + 1]).mkdir()
            return ""

        with patch.object(bundle_tool, "_toolchain"), patch.object(bundle_tool, "_host", return_value="linux-x86_64"):
            run = partial(bundle_tool.install, bundle, prefix, digest)
            with patch.object(bundle_tool, "_run", side_effect=subprocess.CalledProcessError(1, ["uv"])):
                with self.assertRaises(subprocess.CalledProcessError):
                    run()
            self.assertFalse(prefix.exists())
            with patch.object(bundle_tool, "_run", side_effect=fake_process):
                self.assertEqual(run(), "a" * 40)
                self.assertTrue((prefix / "vjsmag-workstation").exists())
                with self.assertRaises(ValueError):
                    run()
            wheel.write_bytes(b"tamper")
            with self.assertRaises(ValueError):
                run()

    def test_build_keeps_uv_metadata_out_of_verified_bundle(self):
        repository = Path(__file__).resolve().parents[1]
        bundle = self.folder / "verified-build"

        def fake_process(*argv, env=None, **_kwargs):
            if argv[:3] == ("git", "rev-parse", "HEAD"):
                return "b" * 40
            if argv[:2] == ("uv", "build"):
                wheels = Path(argv[argv.index("--out-dir") + 1])
                wheels.mkdir()
                (wheels / ".gitignore").write_text("*")
                (wheels / "vjsmag-0.1.0-py3-none-any.whl").write_bytes(b"fixture")
            if argv[:2] == ("cargo", "build"):
                cargo_bin = Path(env["CARGO_TARGET_DIR"]) / "release" / "vjsmag-bounded-text"
                cargo_bin.parent.mkdir(parents=True)
                cargo_bin.write_bytes(b"fixture")
            return ""

        with patch.object(bundle_tool, "_toolchain"), patch.object(bundle_tool, "_host", return_value="linux-x86_64"):
            with patch.object(bundle_tool, "_run", side_effect=fake_process):
                checksum = bundle_tool.build(repository, bundle)
                manifest, _ = bundle_tool._verify(bundle, checksum)
        self.assertEqual(manifest["source_sha"], "b" * 40)
        self.assertFalse((bundle / ".gitignore").exists())

    def test_command_diagnostics_do_not_print_private_content(self):
        _, binding = self.enroll()
        selection = self.folder / "selection.json"
        atomic_write(selection, [binding])
        buffer = []
        with patch("builtins.print", side_effect=lambda *args, **_kwargs: buffer.extend(args)):
            self.assertEqual(main(["--root", str(self.root), "load", "--catalog", str(selection)]), 0)
            self.assertEqual(main(["--root", str(self.root), "citation", "--selection", str(selection),
                                   "--output", str(self.folder / "proof.json")]), 0)
        self.assertNotIn(PASSAGE, "".join(buffer))
        self.assertNotIn("urn:fixture:reference", "".join(buffer))
        self.assertIn(PASSAGE, (self.folder / "proof.json").read_text())
