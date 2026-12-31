from contextlib import contextmanager
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import pytest

from vjsmag.local_runtime import LocalRoute
from vjsmag.verification import Verifier
from vjsmag.verification_benchmark import _model_input, _model_response, measure
from vjsmag.verification_fixtures import ACTOR, open_fixture, seed, source, suite
from vjsmag.verification_plan import compile_request
from vjsmag.verification_types import Operation, Plan, Quantity, Step, Unit, parse_request
from vjsmag.verify_cli import json_record


@pytest.fixture(scope="module")
def fixture(tmp_path_factory: pytest.TempPathFactory):
    cases, records = suite()
    with open_fixture(tmp_path_factory.mktemp("verification")) as journal:
        yield Verifier(seed(journal, records), source(journal)), journal, cases


def test_fifty_multidisciplinary_gold_cases(fixture):
    verifier, _, cases = fixture
    assert len(cases) == 50
    assert {item.domain for item in cases} == {"network", "projection", "compatibility", "attribution", "editorial", "mixed", "adversarial"}
    for case in cases:
        report = verifier.answer(case.request)
        assert tuple(item.value for item in report.conclusions) == case.answer, case.name
        assert report.decision.code == (case.stop or "checks_passed"), case.name
        if case.stop:
            assert not report.intermediate and report.status == "abstain"
        else:
            assert report.verification_passes == 2 and report.status == "verified_candidate"
            assert all(item.citations or item.assumptions for item in report.conclusions)


def test_packet_budgets_and_projection_have_explicit_provenance(fixture):
    verifier, _, cases = fixture
    network = verifier.answer(cases[0].request)
    assert network.conclusions[0].value == Quantity(Fraction(94_000_000), Unit.BIT_RATE)
    assert len(network.conclusions[0].citations) == 2
    assert len(network.conclusions[1].citations) == 3
    assert len(network.conclusions[0].assumptions) == 4
    projection = verifier.answer(cases[8].request)
    assert tuple(item.value for item in projection.conclusions) == (
        Quantity(Fraction(5), Unit.METRE), Quantity(Fraction(45, 16), Unit.METRE),
    )
    assert projection.conclusions[0].citations == ()
    assert projection.conclusions[1].assumptions == ("distance", "throw_ratio", "aspect")


def test_cycles_and_disconnected_steps_are_rejected_before_access(fixture):
    verifier, _, cases = fixture
    with patch.object(type(verifier.evidence), "open", side_effect=AssertionError):
        cycle = Plan((Step("a", Operation.WIDTH, ("b", "c")), Step("b", Operation.HEIGHT, ("a", "c")),
                      Step("c", Operation.GIVEN, assumption="aspect")),
                     ("a",), (cases[8].request.assumptions[2],))
        assert verifier.verify(cycle).decision.code == "circular_reasoning"
        normal = compile_request(cases[8].request)
        unused = replace(normal, steps=(*normal.steps, Step("unused", Operation.GIVEN, assumption="aspect")))
        assert verifier.verify(unused).decision.code == "unused_step"
        invalid = replace(normal, conclusions=(normal.steps[0].id,))
        # The invalid conclusion also makes the otherwise valid calculation steps unreachable.
        assert verifier.verify(invalid).decision.code == "unused_step"


def test_invalid_intermediate_result_cannot_be_certified(fixture):
    verifier, _, cases = fixture
    original = __import__("vjsmag.verification", fromlist=["packetized"]).packetized

    def broken(*args):
        return replace(original(*args), value=Fraction(1))

    with patch("vjsmag.verification.packetized", side_effect=broken):
        report = verifier.answer(cases[0].request)
    assert report.decision.code == "contradictory_results"
    assert report.decision.step == "network.ndi"
    assert report.conclusions == () and report.intermediate == ()


def test_withdrawal_between_passes_suppresses_all_output(tmp_path: Path):
    class WithdrawOnRecheck:
        def __init__(self, verifier, journal, target):
            self.verifier, self.journal, self.target = verifier, journal, target
            self.reads = 0

        @contextmanager
        def open(self, ids):
            self.reads += 1
            if self.reads == 2:
                self.journal.withdraw_source(self.target, reviewer=ACTOR, reason="Synthetic retraction during verification")
            with self.verifier.evidence.open(ids) as found:
                yield found

    cases, records = suite()
    request = cases[0].request
    with open_fixture(tmp_path) as journal:
        pins = set(request.goals[0].evidence)
        verifier = Verifier(seed(journal, tuple(row for row in records if row.key in pins)), source(journal))
        target = verifier.answer(request).conclusions[0].citations[0].source
        result = replace(verifier, evidence=WithdrawOnRecheck(verifier, journal, target)).answer(request)
    assert result.decision.code == "evidence_changed"
    assert result.verification_passes == 1
    assert not result.conclusions and not result.intermediate


def test_semantic_slots_prevent_swapping_protocol_headers(fixture):
    verifier, _, cases = fixture
    plan = compile_request(cases[0].request)
    steps = tuple(replace(step, requires=("network.source0", "network.given2", "network.given3"))
                  if step.id == "network.ndi" else step for step in plan.steps)
    # Keep both packet assumptions reachable so that failure is about the slot assignment.
    steps = tuple(replace(step, requires=("network.source1", "network.given0", "network.given1"))
                  if step.id == "network.aes67" else step for step in steps)
    assert verifier.verify(replace(plan, steps=steps)).decision.code == "invalid_dependencies"


def test_strict_wire_formats_report_values_and_reject_reasoning_text():
    cases, records = suite()
    assert parse_request(json_record(cases[8].request)) == cases[8].request
    assert _model_response('{"status":"candidate","answers":[{"value":"5/2","unit":"m"}]}') == (
        (Quantity(Fraction(5, 2), Unit.METRE),), True,
    )
    assert _model_response('{"status":"candidate","status":"abstain","answers":[]}') == ((), False)
    assert _model_response('{"status":"candidate","answers":["unsupported"],"reasoning":"made up"}') == ((), False)
    assert _model_response('{"status":"candidate","answers":[{"value":"5","unit":"yards"}]}') == ((), False)
    available = tuple(row for row in records if row.allowed)
    case = next(item for item in cases if item.name == "withheld-evidence")
    serialized = _model_input(case, available, None)
    assert "withheld-lab" not in serialized
    assert "verified_tool_values" in serialized


def test_missing_journal_is_an_explicit_failure_without_results(fixture):
    verifier, _, cases = fixture
    with patch.object(type(verifier.evidence), "open", side_effect=OSError("private path")):
        report = verifier.answer(cases[0].request)
    assert report.decision.code == "evidence_unavailable"
    assert not report.conclusions and not report.intermediate


def test_model_adapter_checks_proposals_against_tool_results():
    cases, _ = suite()
    request = (cases[8],)  # Projection uses only scenario assumptions.
    prompts = []

    def fake_loopback(route, payload):
        import json

        packet = json.loads(payload["messages"][1]["content"])
        prompts.append(packet["verified_tool_values"])
        return {"model": route.model, "choices": [{"message": {
            "content": '{"status":"candidate","answers":[{"value":"9","unit":"m"},{"value":"8","unit":"m"}]}'
        }}]}

    route = LocalRoute(8764, "synthetic-connection", True)
    with (patch("vjsmag.verification_benchmark.suite", return_value=(request, ())),
          patch("vjsmag.verification_benchmark.request_loopback", side_effect=fake_loopback)):
        direct = measure("direct_model", route)
        assisted = measure("tool_assisted_model", route)
    assert direct["counts"]["abstentions"] == 0
    assert assisted["counts"]["abstentions"] == 1
    assert assisted["stops"] == {"model_output_mismatch": 1}
    assert prompts == [None, [{"value": "5", "unit": "m"}, {"value": "45/16", "unit": "m"}]]
