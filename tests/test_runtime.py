import json
import unittest
from dataclasses import replace
from vjsmag.local_runtime import LocalRoute, generate
from vjsmag.retrieval import search
from vjsmag.evidence import Review
from test_core import fixture


class Runtime(unittest.TestCase):
    def test_private_never_calls_runtime(self):
        e,c,r,ctx=fixture()
        hits=search("Sonar",(c,),{e.id:e},(r,),ctx)
        def fail(*args):
            raise AssertionError("private reached transport")
        self.assertEqual(generate(LocalRoute(8080,"fixture",True),hits,ctx,transport=fail).status,
                         "extractive_candidate")

    def test_public_model_output_not_approval(self):
        e,c,r,ctx=fixture()
        e=replace(e,access="public")
        r=replace(r,evidence_id=e.id)
        hits=search("Sonar",(c,),{e.id:e},(r,),ctx)
        def fake(route,payload):
            return {"model":"fixture","choices":[{"message":{"content":json.dumps({"candidate":"example","cited_ids":[e.id]})}}]}
        self.assertEqual(generate(LocalRoute(8080,"fixture",True),hits,ctx,transport=fake).status,
                         "unverified_model_candidate")
        def forged(route,payload):
            return {"model":"fixture","choices":[{"message":{"content":json.dumps({"candidate":"example","cited_ids":["forged"]})}}]}
        self.assertEqual(generate(LocalRoute(8080,"fixture",True),hits,ctx,transport=forged).status,
                         "extractive_candidate")
