from pathlib import Path
import tempfile
from threading import Event as CancelEvent
import unittest
from unittest.mock import patch

from vjsmag.benchmark_cases import Case, Document, Reply, speech_errors, suite_digest
from vjsmag.benchmark_metrics import (
    Backend, Budget, Code, Device, Event, Family, Journal, Outcome, Phase, Task, run_id, serialize, summarize,
)
from vjsmag.benchmark_runner import Failure, Limits, Observation, Profile, run_benchmark

CANARY = "synthetic confidential source and reader name"
DOCS = (Document("E01", "The fixture model number is AV-70."),)
CASE = Case(Task.AV, "Which fixture model is " + CANARY, ("AV-70",), ("E01",))
PROFILE = Profile(Family.RETRIEVAL, Backend.SQLITE, Device.CPU, 4096, frozenset({Task.AV}))


class Fake:
    def __init__(self, respond):
        self.respond = respond

    def ready(self, deadline):
        pass

    def run(self, work, deadline):
        return self.respond()

    def close(self):
        pass


def accepted():
    return Observation(Reply("AV-70 " + CANARY, ("E01",)), input_tokens=3, output_tokens=7, first_token_us=2000,
                       decode_us=6000, peak_rss_bytes=11, cache_hit=False)


class BenchmarkTests(unittest.TestCase):
    def test_prompts_answers_source_titles_and_raw_exceptions_never_serialize(self):
        def boom():
            raise RuntimeError(CANARY)

        for responder in (accepted, boom):
            with self.subTest(responder=responder):
                (event,) = run_benchmark(
                    PROFILE, (CASE,), DOCS, lambda _: Fake(responder), Limits(), Budget(None, None),
                )
                self.assertNotIn(CANARY, serialize(event))
                self.assertNotIn("prompt", serialize(event))
                self.assertNotIn("source_title", serialize(event))
                self.assertNotIn("case_id", serialize(event))
                self.assertEqual(event.code, Code.RUNTIME if responder is boom else Code.ACCEPTED)

    def test_retries_charge_both_and_zero_denominators_are_unavailable(self):
        opened = []

        def timeout():
            raise Failure(Code.TIMEOUT)

        def open_session(_):
            opened.append(1)
            return Fake(timeout if len(opened) == 1 else accepted)

        events = run_benchmark(PROFILE, (CASE,), DOCS, open_session, Limits(retries=1), Budget(None, None))
        self.assertEqual([event.attempt for event in events], [1, 2])
        self.assertEqual([event.code for event in events], [Code.TIMEOUT, Code.ACCEPTED])
        self.assertEqual(len({event.run_id for event in events}), 1)
        self.assertEqual(summarize(events)["accepted_task_accuracy"], 1)
        self.assertIsNone(summarize(events)["local_cost_per_accepted_microunits"])
        self.assertIsNone(summarize(())["accepted_task_accuracy"])
        self.assertIsNone(summarize(())["first_token_ms"]["p95"])

    def test_hand_calculated_cost_latency_and_precision(self):
        base = dict(run_id=run_id(), task=Task.AV, family=Family.RETRIEVAL, backend=Backend.SQLITE,
                    device=Device.CPU, phase=Phase.COLD, executed=True)
        a = Event(**base, outcome=Outcome.ERROR, code=Code.TIMEOUT, wall_us=10_000,
                  estimated_local_microunits=2)
        b = Event(**base, attempt=2, outcome=Outcome.ACCEPTED, code=Code.ACCEPTED, wall_us=30_000,
                  estimated_local_microunits=6, output_tokens=5, decode_us=4000,
                  citations=2, correct_citations=1, hit_at_5=True)
        summary = summarize((a, b))
        self.assertEqual(summary["wall_ms"], {"p50": 20, "p95": 30})
        self.assertEqual(summary["local_cost_per_accepted_microunits"], 8)
        self.assertEqual(summary["decode_tokens_per_second"], {"p50": 1000, "p95": 1000})
        self.assertEqual(summary["citation_precision"], .5)
        self.assertEqual(summary["provider_billing_microunits"], 0)
        with self.assertRaisesRegex(ValueError, "duplicate_event"):
            summarize((a, a))

    def test_budget_reservation_blocks_dispatch_and_accounts_for_price_changes(self):
        def forbidden(_):
            self.fail("dispatched without a budget")

        for budget in (Budget(1, 1000), Budget(1000, None)):
            (event,) = run_benchmark(PROFILE, (CASE,), DOCS, forbidden, Limits(), budget)
            self.assertEqual((event.code, event.executed), (Code.BUDGET, False))
        cheap, expensive = Budget(10, 4), Budget(10, 8)
        for ledger, amount in ((cheap, 4), (expensive, 8)):
            key = (run_id(), 1)
            self.assertTrue(ledger.reserve(key, 1_000_000))
            self.assertFalse(ledger.reserve(key, 1_000_000))
            self.assertEqual(ledger.settle(key, 1_000_000), amount)
            self.assertFalse(ledger.reserve(key, 1_000_000))

    def test_concurrency_and_cancellation(self):
        waits = CancelEvent()
        waits.set()
        events = run_benchmark(PROFILE, (CASE, CASE), DOCS, None, Limits(workers=2), Budget(None, None),
                               cancel=waits)
        self.assertEqual([item.code for item in events], [Code.CANCELLED, Code.CANCELLED])
        self.assertTrue(all(not item.executed for item in events))

        def stop():
            raise KeyboardInterrupt

        events = run_benchmark(PROFILE, (CASE, CASE), DOCS, lambda _: Fake(stop), Limits(), Budget(None, None))
        self.assertEqual([item.code for item in events], [Code.CANCELLED, Code.CANCELLED])
        self.assertEqual([item.executed for item in events], [True, False])

    def test_resource_limit_outcomes_are_sanitized(self):
        for observation, code in (
            (Observation(Reply("AV-70"), output_tokens=4), Code.TOKENS),
            (Observation(Reply("AV-70"), peak_rss_bytes=1024**3), Code.MEMORY),
        ):
            (event,) = run_benchmark(PROFILE, (CASE,), DOCS, lambda _: Fake(lambda: observation),
                                     Limits(memory_mib=128, output_tokens=3), Budget(None, None))
            self.assertEqual(event.code, code)

    def test_held_out_pack_is_exact_and_case_results_do_not_reveal_identifiers(self):
        held = (Case(Task.AV, CANARY, ("AV-70",), ("E01",), split="approved_held_out"),)
        with self.assertRaises(PermissionError):
            run_benchmark(PROFILE, held, DOCS, None, Limits(), Budget(None, None))
        (event,) = run_benchmark(PROFILE, held, DOCS, lambda _: Fake(accepted), Limits(), Budget(None, None),
                                 approved_suite_sha256=suite_digest(held, DOCS))
        self.assertEqual(event.outcome, Outcome.ACCEPTED)
        self.assertNotIn(CANARY, serialize(event))
        self.assertEqual(speech_errors("the signal is ready", "signal is ready now"), (4, 2))

    def test_prepare_cannot_add_text_outside_the_approved_corpus(self):
        def unexpected():
            self.fail("unapproved text reached a session")

        (event,) = run_benchmark(
            PROFILE, (CASE,), DOCS, lambda _: Fake(unexpected), Limits(), Budget(None, None),
            prepare=lambda _: (Document("E01", CANARY),),
        )
        self.assertEqual((event.code, event.executed), (Code.EVIDENCE, False))
        self.assertNotIn(CANARY, serialize(event))

    def test_journal_requires_mode_and_expires_idempotent_events(self):
        event = run_benchmark(PROFILE, (CASE,), DOCS, lambda _: Fake(accepted), Limits(), Budget(None, None))[0]
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "private"
            with patch("vjsmag.benchmark_metrics.time", return_value=100):
                journal = Journal(directory, retention_hours=1)
                try:
                    self.assertTrue(journal.append(event))
                    self.assertFalse(journal.append(event))
                    self.assertEqual(journal.count(), 1)
                    self.assertNotIn(CANARY.encode(), (directory / "benchmark.sqlite3").read_bytes())
                    with patch("vjsmag.benchmark_metrics.time", return_value=3700):
                        self.assertEqual(journal.count(), 0)
                finally:
                    journal.close()
            self.assertEqual((directory / "benchmark.sqlite3").stat().st_mode & 0o777, 0o600)
