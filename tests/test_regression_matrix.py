"""60 development regressions across five families. Not blind or production evaluations."""
import unittest
from dataclasses import replace
from datetime import timedelta
from fractions import Fraction
from vjsmag.editorial import exact_quote
from vjsmag.domain import Port, Segment, signal_status, segments_valid
from vjsmag.retrieval import search, Context
from vjsmag.gateway import answer
from vjsmag.preview import inspect_html
from vjsmag.evidence import Evidence, Review
from test_core import fixture


class Matrix(unittest.TestCase):
    def test_editorial_12(self):
        e,c,r,ctx=fixture()
        quote_grant=replace(ctx.grants[0],action="quote")
        ctx=replace(ctx,grants=ctx.grants+(quote_grant,))
        hit=search("Sonar",(c,),{e.id:e},(r,),ctx)[0]
        cases=[("Sónar","literal_match_requires_editor"),("synthetic","literal_match_requires_editor"),
               ("slate","literal_match_requires_editor"),("Sónar synthetic slate","literal_match_requires_editor"),
               ("Sonar","not_literal_match"),("SLATE","not_literal_match"),("invented","not_literal_match"),
               ("","insufficient_evidence"),(" ","insufficient_evidence"),("slate!","not_literal_match"),
               ("2024","not_literal_match"),("different artist","not_literal_match")]
        for query,expected in cases:
            with self.subTest(query=query):
                self.assertEqual(exact_quote(query,hit,ctx),expected)

    def test_signal_12(self):
        source=Port("out","fixture","1","fixture",Fraction(60),"spec")
        sink=replace(source,direction="in")
        cases=[(source,sink,"documented_match"),(source,source,"incompatible"),
               (replace(source,direction="in"),sink,"incompatible"),
               (source,replace(sink,protocol=None),"insufficient_evidence"),
               (source,replace(sink,revision=None),"insufficient_evidence"),
               (source,replace(sink,connector=None),"insufficient_evidence"),
               (source,replace(sink,frame_rate=None),"insufficient_evidence"),
               (source,replace(sink,evidence_locator=None),"insufficient_evidence"),
               (source,replace(sink,protocol="other"),"requires_review"),
               (source,replace(sink,revision="2"),"requires_review"),
               (source,replace(sink,connector="other"),"requires_review"),
               (source,replace(sink,frame_rate=Fraction(60000,1001)),"requires_review")]
        for i,(a,b,expected) in enumerate(cases):
            with self.subTest(case=i):
                self.assertEqual(signal_status(a,b)[0],expected)

    def test_search_12(self):
        e,c,r,ctx=fixture()
        cases=[("Sónar",True),("Sonar",True),("SONAR",True),("slate",True),("synthetic",True),
               ("Sonar slate",True),("slate sonar",True),("missing",False),("",False),("???",False),
               ("Sonar missing",False),("unrelated",False)]
        for query,expected in cases:
            with self.subTest(query=query):
                self.assertEqual(bool(search(query,(c,),{e.id:e},(r,),ctx)),expected)

    def test_engineering_12(self):
        cases=[("<h1>A</h1>",()),("<h1>A</h1><h1>B</h1>",("h1_count",)),
               ("",("h1_count",)),("<h1>A</h1><img>",("missing_image_alt",)),
               ('<h1>A</h1><img alt="">',()),('<h1 id="x">A</h1><a href="#x">x</a>',()),
               ('<h1>A</h1><a href="#missing">x</a>',("missing_local_anchor",)),
               ('<h1 id="x">A</h1><p id="x">B</p>',("duplicate_id",)),
               ('<h1>A</h1><a href="https://example.invalid/#x">x</a>',()),
               ('<h1>A</h1><a href="/elsewhere#x">x</a>',()),
               ('<img><img>',("h1_count","missing_image_alt","missing_image_alt")),
               ('<h1>A</h1><a href="#x">x</a><a href="#y">y</a>',("missing_local_anchor","missing_local_anchor"))]
        for i,(html,expected) in enumerate(cases):
            with self.subTest(case=i):
                self.assertEqual(inspect_html(html),expected)

    def test_media_12(self):
        s=Segment(0,100,"","silence")
        cases=[((s,),100,True),((s,),99,False),((replace(s,text="invented"),),100,False),
               ((replace(s,kind="other"),),100,False),((replace(s,start_ms=-1),),100,False),
               ((replace(s,end_ms=0),),100,False),((replace(s,kind="speech",text="fixture"),),100,True),
               ((s,Segment(100,150,"","non_speech")),150,True),
               ((s,Segment(50,150,"","silence")),150,False), ((),0,True),((),-1,False),
               ((Segment(10,20,"","silence"),),100,True)]
        for i,(segments,duration,expected) in enumerate(cases):
            with self.subTest(case=i):
                self.assertEqual(segments_valid(segments,duration),expected)
