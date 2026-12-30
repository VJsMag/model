import json
import unittest
from datetime import datetime, timedelta, timezone
from vjsmag.drive import Item, inventory, diff, candidate_rows
from vjsmag.authority import Authority, SourceAuthority
from vjsmag.evidence import Evidence, Claim
from vjsmag.policy import Grant
from vjsmag.retrieval import search
from vjsmag.gateway import answer
from vjsmag.telemetry import Run, aggregate
from vjsmag.evaluation import Case, Observation, score

NOW = datetime(2026,1,1,tzinfo=timezone.utc)


PRINCIPAL = "synthetic-editor"
PURPOSE = "research"


def fixture_grants(evidence):
    return tuple(
        Grant(evidence.source_ref, evidence.revision, PRINCIPAL, "editor", PURPOSE, action,
              NOW + timedelta(days=1), True, destination)
        for action, destination in (
            ("intake", "local"), ("review", "local"), ("index", "local"),
            ("retrieve", "local"), ("infer", "local"), ("quote", "local"),
            ("generate", "loopback"), ("export", "public_export"),
        )
    )


def attachment(evidence, **extra):
    return json.dumps({
        "locator": evidence.locator, "passage": evidence.passage, "version": evidence.version, **extra,
    }).encode()


def attach(context, evidence, claim, *, review=True):
    authority = context.authority
    authority.set_source(SourceAuthority(
        evidence.source_ref, evidence.revision, evidence.access, frozenset({evidence.id}),
    ))
    assert authority.intake(context, evidence.source_ref, evidence.revision, attachment(evidence)) == evidence
    authority.register_claim(claim)
    if review:
        assert authority.record_review(context, claim, evidence.id, "supported")


def fixture(*, access="internal", passage="Sónar synthetic slate", route=None,
            prompt_approvals=(), graph_approvals=frozenset(), clock=lambda: NOW, review=True):
    evidence = Evidence("synthetic-1", "r1", "heading 1", passage, access, "1")
    claim = Claim("c1", "Sónar synthetic slate", "fact", "1")
    authority = Authority(
        {PRINCIPAL: "editor", "synthetic-reader": "rights_reviewer"},
        grants=fixture_grants(evidence), local_route=route, prompt_approvals=prompt_approvals,
        graph_approvals=graph_approvals, clock=clock,
    )
    context = authority.context(PRINCIPAL, PURPOSE)
    attach(context, evidence, claim, review=review)
    return evidence, claim, context


class Core(unittest.TestCase):
    def test_inventory(self):
        class Fake:
            def list_children(self,parent,page_token):
                if parent=="root":
                    return ([Item("x","root","1","file","text/csv",True)],None)
                raise AssertionError("shortcut followed")
        data = inventory(Fake(),"root")
        self.assertEqual(diff(data,data)["changed"], ())
        self.assertEqual(diff(data,{})["missing_or_revoked"],("x",))
        self.assertEqual(candidate_rows(b"review,name\napproved,example\n")[0]["review"],"pending")

    def test_inventory_rejects_repeated_pages(self):
        class Fake:
            def list_children(self,parent,page_token):
                return [], "same"
        with self.assertRaises(ValueError):
            inventory(Fake(),"root")

    def test_retrieval_and_revocation(self):
        e,c,ctx = fixture()
        hits = search("Sonar slate",(c,),ctx)
        self.assertEqual(len(hits),1)
        self.assertEqual(answer(hits,ctx).cited_ids,(e.id,))
        self.assertEqual(answer(hits,ctx,destination="hosted").status,"denied")
        self.assertEqual(answer(hits,ctx,max_chars=1).status,"budget_exceeded")
        ctx.authority.revoke_source(e.source_ref)
        self.assertEqual(search("Sonar", (c,), ctx), ())
        self.assertEqual(answer(hits, ctx).status, "denied")

    def test_unreviewed_and_version_mismatch(self):
        e,c,ctx = fixture()
        _, unreviewed, context = fixture(review=False)
        self.assertEqual(search("Sonar", (unreviewed,), context), ())
        self.assertEqual(search("Sonar",(c,),ctx,version="2"),())
        self.assertEqual(answer((),ctx).status,"abstain")

    def test_metrics_and_score(self):
        self.assertIsNone(aggregate(())["p95_ms"])
        self.assertEqual(aggregate((Run("inference","accepted",1,2,3),))["cost_per_accepted_microunits"],3)
        with self.assertRaises(ValueError):
            Run("private text","accepted",1,2,3)
        cases=(Case("a","editorial","denied",frozenset()),)
        result=score(cases,(Observation("a","denied",frozenset({"leak"})),))
        self.assertEqual(result["critical_failures"],1)
        self.assertFalse(result["pilot_ready"])
