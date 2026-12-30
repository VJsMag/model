import unittest
from datetime import date
from fractions import Fraction
from hashlib import sha256
from vjsmag.domain import (
    Guide, Port, Release, Segment, guide_status, segments_valid, signal_status, story_type, version_key,
)
from vjsmag.editorial import Draft, brief
from vjsmag.archive import Capture, restoration_status
from vjsmag.graph import Edge, materialize
from vjsmag.retrieval import search, Context
from test_core import fixture


class Domain(unittest.TestCase):
    def test_story_precedence(self):
        self.assertEqual(story_type({"event_dates":["2026"],"news":True}),"event")
        self.assertEqual(story_type({"retrospective_written":"2026","archive_date_label":"2014"}),"retrospective")
        self.assertGreater(version_key("7.22"),version_key("7.9"))

    def test_signal(self):
        source=Port("out","synthetic","1","synthetic",Fraction(60000,1001),"fixture")
        sink=Port("in","synthetic","1","synthetic",Fraction(60),"fixture")
        self.assertEqual(signal_status(source,sink),("requires_review","different_frame_rate"))
        self.assertEqual(signal_status(source,source)[0],"incompatible")

    def test_media_and_guide(self):
        self.assertTrue(segments_valid((Segment(0,100,"","silence"),),100))
        self.assertFalse(segments_valid((Segment(0,100,"invented words","silence"),),100))
        release=Release("synthetic","edition","1","OS","fixture",True)
        guide=Guide(release,date(2025,1,1),date(2027,1,1),"not_executed","restore")
        self.assertEqual(guide_status(guide,date(2026,1,1),"1"),"not_executed")

    def test_editorial_and_graph_and_archive(self):
        e,c,r,ctx=fixture()
        hits=search("Sonar",(c,),{e.id:e},(r,),ctx)
        self.assertEqual(brief("example",hits,ctx).status,"proposal_only")
        self.assertEqual(Draft("1","old",(e.id,)).revise("2","new").cited_ids,())
        edge=Edge("a","uses","b",e.id)
        self.assertEqual(materialize(frozenset({"a","b"}),(edge,),{e.id:e},ctx,frozenset({edge})),(edge,))
        revoked=Context(ctx.role,ctx.purpose,ctx.now,ctx.grants,frozenset({e.source_ref}))
        self.assertEqual(materialize(frozenset({"a","b"}),(edge,),{e.id:e},revoked,frozenset({edge})),())
        cap=Capture("https://example.invalid","2026",None,sha256(b"example").hexdigest())
        self.assertEqual(restoration_status(cap,b"different"),"changed")
