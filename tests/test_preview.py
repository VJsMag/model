import unittest
from vjsmag.preview import inspect_html, inspect_xml
from vjsmag.monitor import Snapshot, changes


class PreviewTests(unittest.TestCase):
    def test_preview(self):
        self.assertEqual(inspect_html('<h1 id="x">Title</h1><a href="#x">Jump</a><img alt="">'),())
        self.assertEqual(inspect_html('<img><a href="#lost">Jump</a>'),
                         ("h1_count","missing_image_alt","missing_local_anchor"))
        self.assertFalse(inspect_xml("<rss>"))
        self.assertTrue(inspect_xml("<rss/>"))

    def test_monitor(self):
        old=Snapshot("fixture","1","a")
        new=Snapshot("fixture","2","b")
        self.assertEqual(changes((old,),(new,),frozenset({"fixture"})),(("fixture","changed"),))
        self.assertEqual(changes((old,),(new,),frozenset()),())
