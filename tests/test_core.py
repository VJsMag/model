import unittest
from datetime import datetime, timedelta, timezone
from vjsmag.drive import Item, inventory, diff, candidate_rows
from vjsmag.evidence import Evidence, Claim, Review
from vjsmag.policy import Grant
from vjsmag.retrieval import Context, search
from vjsmag.gateway import answer
from vjsmag.telemetry import Run, aggregate
from vjsmag.evaluation import Case, Observation, score

NOW = datetime(2026,1,1,tzinfo=timezone.utc)


def fixture():
    e = Evidence("synthetic-1", "r1", "heading 1", "Sónar synthetic slate", "internal", "1")
    c = Claim("c1", "Sónar synthetic slate", "fact", "1")
    r = Review(c.id,e.id,"supported",True,"synthetic-reviewer")
    grants = tuple(Grant(e.source_ref,e.revision,"editor","research", action,
                         NOW+timedelta(days=1),True) for action in ("index","retrieve","infer"))
    return e,c,r,Context("editor","research",NOW,grants)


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
        e,c,r,ctx = fixture()
        hits = search("Sonar slate",(c,),{e.id:e},(r,),ctx)
        self.assertEqual(len(hits),1)
        self.assertEqual(answer(hits,ctx).cited_ids,(e.id,))
        revoked = Context(ctx.role,ctx.purpose,ctx.now,ctx.grants,frozenset({e.source_ref}))
        self.assertEqual(search("Sonar",(c,),{e.id:e},(r,),revoked),())
        self.assertEqual(answer(hits,revoked).status,"denied")
        self.assertEqual(answer(hits,ctx,destination="hosted").status,"denied")
        self.assertEqual(answer(hits,ctx,max_chars=1).status,"budget_exceeded")

    def test_unreviewed_and_version_mismatch(self):
        e,c,r,ctx = fixture()
        self.assertEqual(search("Sonar",(c,),{e.id:e},(),ctx),())
        self.assertEqual(search("Sonar",(c,),{e.id:e},(r,),ctx,version="2"),())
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
