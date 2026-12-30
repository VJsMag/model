import unittest
from vjsmag.drive import inventory
from vjsmag.drive_api import DOCS, FOLDER, SHEETS, XLSX, DriveChanged, DriveMetadata
from vjsmag.drive import Item


class DriveAPI(unittest.TestCase):
    def test_scoped_http_request_shape(self):
        class Fake(DriveMetadata):
            def _metadata(self, path, params):
                if path == "files/root":
                    return {"id": "root", "mimeType": FOLDER, "trashed": False}
                if path == "files/folder":
                    return {"id": "folder", "parents": ["root"], "mimeType": FOLDER, "trashed": False}
                raise AssertionError("unexpected metadata path")

            def _get(self, params):
                if "'root' in parents" in params["q"]:
                    return {"files":[{"id":"folder","parents":["root"],"name":"folder","version":"1",
                                      "mimeType":"application/vnd.google-apps.folder"},
                                     {"id":"shortcut","parents":["root"],"name":"shortcut","version":"2",
                                      "mimeType":"application/vnd.google-apps.shortcut"}]}
                if "'folder' in parents" in params["q"]:
                    return {"files":[]}
                raise AssertionError("unexpected path")
        client=Fake("synthetic-token","root")
        self.assertEqual(set(inventory(client,"root")),{"folder","shortcut"})
        with self.assertRaises(ValueError):
            client.list_children("outside",None)
        with self.assertRaises(ValueError):
            client.list_children("shortcut",None)

    def test_incomplete_listing_aborts(self):
        class Fake(DriveMetadata):
            def _metadata(self, path, params):
                return {"id": "root", "mimeType": FOLDER, "trashed": False}

            def _get(self, params):
                return {"incompleteSearch":True}
        with self.assertRaises(ValueError):
            inventory(Fake("synthetic-token","root"),"root")

    def test_native_exports_check_root_membership_and_revision_before_and_after(self):
        class Fake(DriveMetadata):
            def __init__(self, mime, *, moved=False, changes=False):
                super().__init__("synthetic-token", "root")
                self.mime = mime
                self.moved = moved
                self.changes = changes
                self.requests = []

            def _metadata(self, path, params):
                if path == "files/root":
                    return {"id": "root", "mimeType": FOLDER, "trashed": False}
                if path == "files/folder":
                    return {"id": "folder", "parents": ["outside" if self.moved else "root"],
                            "mimeType": FOLDER, "trashed": False}
                if path == "files/fixture":
                    return {"id": "fixture", "parents": ["folder"], "mimeType": self.mime,
                            "version": "2" if self.changes and self.requests else "1", "trashed": False,
                            "capabilities": {"canDownload": True}}
                raise AssertionError("unexpected path")

            def _request(self, path, params, limit):
                self.requests.append((path, params))
                return b"synthetic"

        for mime, export in ((DOCS, "text/plain"), (SHEETS, XLSX)):
            client = Fake(mime)
            item = Item("fixture", "folder", "1", "fixture", mime)
            self.assertEqual(client.read_scoped(("folder",), item), b"synthetic")
            self.assertEqual(client.requests, [("files/fixture/export", {"mimeType": export})])
            moved = Fake(mime, moved=True)
            with self.assertRaisesRegex(DriveChanged, "scope_lost"):
                moved.read_scoped(("folder",), item)
            self.assertEqual(moved.requests, [])
            changed = Fake(mime, changes=True)
            with self.assertRaisesRegex(DriveChanged, "revision_changed"):
                changed.read_scoped(("folder",), item)
            self.assertEqual(len(changed.requests), 1)
