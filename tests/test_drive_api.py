import unittest
from vjsmag.drive import inventory
from vjsmag.drive_api import DriveMetadata


class DriveAPI(unittest.TestCase):
    def test_scoped_http_request_shape(self):
        class Fake(DriveMetadata):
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
            def _get(self, params):
                return {"incompleteSearch":True}
        with self.assertRaises(ValueError):
            inventory(Fake("synthetic-token","root"),"root")
