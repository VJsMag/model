import subprocess
import tempfile
import unittest
from pathlib import Path
from vjsmag.repository import snapshot, includes


class RepositoryTests(unittest.TestCase):
    def test_pinned_read_only_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            def git(*args):
                return subprocess.check_output(["git","-C",d,*args],stderr=subprocess.DEVNULL).decode().strip()
            git("init")
            (root/"guide.md").write_text("first\n{% include sample.html %}\n")
            (root/"_site").mkdir()
            (root/"_site"/"duplicate.html").write_text("ignored")
            git("add",".")
            git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-m","fixture")
            sha=git("rev-parse","HEAD")
            (root/"guide.md").write_text("modified working tree")
            blobs=snapshot(root,sha)
            self.assertEqual(len(blobs),1)
            self.assertEqual(includes(blobs[0]),((2,"sample.html"),))
            self.assertIn("first",blobs[0].text)
            with self.assertRaises(ValueError):
                snapshot(root,"HEAD")
