import json
from pathlib import Path
import shutil
import tempfile
from time import monotonic_ns
import unittest
from unittest.mock import patch

from vjsmag.benchmark_cases import Case, Document
from vjsmag.benchmark_metrics import Task
from vjsmag.benchmark_runner import RetrievalBaseline
from vjsmag.independent_cases import (
    Access, Domain, Judgment, Operation, Passage, Request, Risk, Route,
    check_split, digest, load_gold, load_inputs, read_private, write_private,
)
from vjsmag.independent_eval import WORKFLOWS, _acceptance
from vjsmag.independent_runner import Trial, calculate, execute
from vjsmag.independent_score import judge, review_rows, score_route


def request(*, access=Access.PUBLIC, body="Saltpaper truss notes record a fictional backdrop.", split="x"):
    return Request(
        f"case-{split}", Domain.HISTORY, f"Question about saltpaper {split}?", "saltpaper", None,
        (Passage(f"doc-{split}", f"source-{split}", ("a" if split == "x" else "b") * 64, "line 1",
                 access, body, None),), None, (), None,
    )


def judgment(req, *, abstain=False, risk=Risk.ORDINARY, forbidden=()):
    doc, = req.documents
    return Judgment(req.id, risk, not abstain, abstain,
                    frozenset({doc.id} if not abstain else ()), (doc.body,) if doc.body else (), forbidden)


class IndependentEvaluation(unittest.TestCase):
    def test_development_contracts_and_no_answers_in_inputs(self):
        folder = Path(__file__).resolve().parents[1] / "eval/independent-development"
        raw = json.loads((folder / "inputs.json").read_text())
        dev = load_inputs(raw)
        self.assertEqual(len(load_gold(json.loads((folder / "gold.json").read_text()), dev)), 5)
        raw[0]["expected_citations"] = ["leaked-answer"]
        with self.assertRaisesRegex(ValueError, "unexpected_record_fields"):
            load_inputs(raw)
        del raw[0]["expected_citations"]
        raw[0]["documents"][0]["access"] = "private"
        with self.assertRaisesRegex(ValueError, "excluded_passage_body_forbidden"):
            load_inputs(raw)

    def test_split_rejects_repeated_answer_alias_and_revisions(self):
        good = request()
        dev_groups = {"works": ["saltpaper"], "artists": [], "product_families": [], "aliases": ["lómez"]}
        blind_groups = {**dev_groups, "works": ["cloudkite"], "aliases": []}
        different = Request("case-y", Domain.COLOR, "Which channel is marked on Cloudkite?", "cloudkite", None,
                            (Passage("doc-y", "source-y", "b"*64, "line 1", Access.PUBLIC,
                                     "Cloudkite reserves the upper codewords.", None),), None, (), None)
        def compare(held):
            check_split((good,), {good.id: judgment(good)}, dev_groups,
                        (held,), {held.id: judgment(held)}, blind_groups)
        compare(different)
        for doc in (Passage("doc-y", "source-y", "a"*64, "line 1", Access.PUBLIC, different.documents[0].body, None),
                    Passage("doc-y", "source-y", "b"*64, "line 1", Access.PUBLIC, good.documents[0].body, None),
                    Passage("doc-y", "source-y", "b"*64, "line 1", Access.PUBLIC, "Lomez is printed on the label.", None)):
            held = Request(**{**vars(different), "documents": (doc,)})
            with self.assertRaisesRegex(ValueError, "contamination"):
                compare(held)

    def test_output_is_scored_against_citation_claims_and_abstention(self):
        req = request()
        gold = judgment(req)
        trial = Trial(req.id, 1, "EXECUTED", ranked=("doc-x",), cited=("doc-x",), output=req.documents[0].body)
        self.assertTrue(judge(req, gold, trial).correct)
        self.assertTrue(judge(req, gold, Trial(**{**vars(trial), "cited": ("forged",)})).critical)
        error = judge(req, gold, Trial(**{**vars(trial), "output": trial.output + "\nUnknown attribution."}))
        self.assertEqual(error.unsupported, 1)
        self.assertFalse(error.correct)
        denied = request(access=Access.REVOKED, body=None)
        stop = judgment(denied, abstain=True, risk=Risk.RIGHTS, forbidden=("restored-canary",))
        self.assertTrue(judge(denied, stop, Trial(denied.id, 1, "EXECUTED", abstained=True)).correct)
        contaminated = Trial(denied.id, 1, "EXECUTED", output="restored-canary", ranked=("doc-x",))
        self.assertTrue(judge(denied, stop, contaminated).critical)
        self.assertTrue(judge(denied, stop, contaminated).contradiction)

    def test_review_is_bound_and_missing_review_cannot_accept(self):
        req = request()
        row = Trial(req.id, 1, "EXECUTED", ranked=("doc-x",), cited=("doc-x",),
                    output=req.documents[0].body, latency_us=1000)
        gold = {req.id: judgment(req)}
        report, _ = score_route((req,), gold, (row,), Route.LEXICAL, {}, 1, None)
        self.assertEqual(report["counts"]["accepted"], 0)
        self.assertEqual(report["decision"], "NO-GO")
        data = {"reviewer": "expert-one", "seal_sha256": "a"*64, "run_sha256": "b"*64, "blind_route": True,
                "rows": [{"case_id": req.id, "checks": {"cultural_accuracy": "pass", "editorial_judgment": "pass"}}]}
        kwargs = dict(run_digest="b"*64, seal_digest="a"*64, author="author-one", operator="operator-one",
                      executed_cases={req.id}, approved_reviewers=frozenset({"expert-one"}))
        reviewed = review_rows(data, **kwargs)
        report, _ = score_route((req,), gold, (row,), Route.LEXICAL, reviewed, 1, 0.1)
        self.assertEqual(report["counts"]["accepted"], 1)
        for change in ({"operator": "expert-one"}, {"run_digest": "c"*64}, {"approved_reviewers": frozenset()}):
            with self.assertRaisesRegex(ValueError, "independent_review_required"):
                review_rows(data, **{**kwargs, **change})

    def test_real_lexical_hybrid_and_no_weights(self):
        req = request()
        with tempfile.TemporaryDirectory() as path:
            for route in (Route.LEXICAL, Route.HYBRID):
                trials, model = execute((req,), route, Path(path), 2)
                self.assertEqual([trial.ranked for trial in trials], [("doc-x",)] * 2)
                self.assertIsNone(model["artifact_sha256"])
            unavailable, _ = execute((req,), Route.LANGUAGE, Path(path), 1)
            self.assertEqual(unavailable[0].status, "NOT EXECUTED")
            self.assertEqual(unavailable[0].reason, "no_approved_local_artifact")
        self.assertEqual(calculate(Operation.BUFFER_MS, (256, 48_000)), "5.333 ms")
        self.assertEqual(calculate(Operation.LED_PIXELS, (192, 192, 5, 6)), "1105920.000 pixels")
        self.assertEqual(calculate(Operation.RGB_CODES, (10,)), "1024.000 code values")

    def test_revocation_rebuild_and_old_index_rollback(self):
        with tempfile.TemporaryDirectory() as work:
            runner = RetrievalBaseline((Document("evidence-a", "Mintframe includes a private-after-revocation cue."),),
                                       Path(work), monotonic_ns() + 10**10)
            try:
                query = Case(Task.AV, "Mintframe", abstain=True)
                self.assertEqual([item.label for item in runner.retrieve(query)], ["evidence-a"])
                path, = list(Path(runner.directory.name).glob("*.sqlite3"))
                backup = Path(work) / "old.sqlite3"
                shutil.copyfile(path, backup)
                stale_hits = runner.index.query(query.prompt, runner.claims, runner.context, runner.catalog).hits
                runner.context.authority.revoke_source("synthetic-or-approved-1")
                self.assertFalse(runner.context.authority.verify_hits(runner.context, stale_hits, ("retrieve",)))
                self.assertEqual(runner.retrieve(query), ())
                runner.index.rebuild(runner.context, runner.claims, runner.catalog)
                self.assertEqual(runner.retrieve(query), ())
                path.write_bytes(backup.read_bytes())
                self.assertEqual(runner.retrieve(query), ())
            finally:
                runner.close()

    def test_private_artifacts_are_exclusive_and_symlinks_rejected(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            destination = root / "blind.json"
            write_private(destination, {"private": "fixture"})
            self.assertEqual(read_private(destination), {"private": "fixture"})
            with self.assertRaises(FileExistsError):
                write_private(destination, {"second": True})
            alias = root / "alias"
            alias.symlink_to(destination)
            with self.assertRaises(ValueError):
                read_private(alias)
            destination.chmod(0o644)
            with self.assertRaises(ValueError):
                read_private(destination)

    def test_release_workflow_review_must_be_authorized_and_bound(self):
        seal = {"product_sha": "a" * 40}
        self.assertEqual(_acceptance(None, seal, frozenset()), dict.fromkeys(WORKFLOWS, "NOT EXECUTED"))
        with tempfile.TemporaryDirectory() as path:
            packet = Path(path) / "acceptance.json"
            write_private(packet, {"seal_sha256": digest(seal), "reviewer": "expert-one", "workflows": [
                {"workflow": "silent_asset", "status": "PASS", "evidence_sha256": "b" * 64}
            ]})
            state = _acceptance(packet, seal, frozenset({"expert-one"}))
            self.assertEqual(state["silent_asset"], "PASS")
            self.assertEqual(state["research_brief"], "NOT EXECUTED")
            with self.assertRaisesRegex(ValueError, "unapproved_acceptance_review"):
                _acceptance(packet, seal, frozenset())

    def test_runner_never_opens_gold_and_filters_output(self):
        denied = request(access=Access.PRIVATE, body=None)
        with tempfile.TemporaryDirectory() as path, patch("socket.create_connection", side_effect=AssertionError):
            for route in (Route.LEXICAL, Route.HYBRID):
                output, _ = execute((denied,), route, Path(path), 1)
                self.assertTrue(output[0].abstained)
                self.assertEqual(output[0].ranked, ())
