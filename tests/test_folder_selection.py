import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image
from photo_organizer import engine, server


class FolderSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent)
        self.root = Path(self.temp.name)
        self.a, self.b = self.root / "a", self.root / "b"
        self.a.mkdir()
        self.b.mkdir()
        Image.new("RGB", (3, 3), "red").save(self.a / "first.png")
        (self.a / "duplicate.png").write_bytes((self.a / "first.png").read_bytes())
        Image.new("RGB", (3, 3), "blue").save(self.b / "other.png")
        self.state = patch.object(engine, "STATE_DIR", self.root / "state")
        self.state.start()
        self.http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:" + str(self.http.server_port)

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        self.state.stop()
        self.temp.cleanup()

    def get(self, path):
        with urlopen(self.url + path) as response:
            return json.load(response)

    def post(self, path, data):
        request = Request(self.url + path, data=json.dumps(data).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request) as response:
            return json.load(response)

    def choose(self, folder):
        with patch.object(server, "choose_folder", return_value=folder):
            return self.post("/api/choose-folder", {})["selection"]

    def test_selection_execution_and_restore_are_folder_specific(self):
        a_id = self.choose(self.a)
        b_id = self.choose(self.b)
        a_plan = self.get("/api/plan?selection=" + a_id)
        b_plan = self.get("/api/plan?selection=" + b_id)
        self.assertEqual((a_plan["total_files"], a_plan["files_to_remove"]), (2, 1))
        self.assertEqual((b_plan["total_files"], b_plan["files_to_remove"]), (1, 0))
        self.post("/api/execute", {"selection": a_id, "review_token": a_plan["review_token"]})
        self.assertEqual(len(engine.iter_image_files(self.a)), 1)
        self.assertTrue((self.b / "other.png").exists())
        self.assertFalse(self.get("/api/plan?selection=" + b_id)["has_snapshot"])
        self.post("/api/restore", {"selection": a_id})
        self.assertTrue((self.a / "first.png").exists())
        self.assertTrue((self.a / "duplicate.png").exists())
        self.assertTrue((self.b / "other.png").exists())

    def test_changed_files_invalidate_approval(self):
        selection = self.choose(self.a)
        plan = self.get("/api/plan?selection=" + selection)
        Image.new("RGB", (3, 3), "green").save(self.a / "new.png")
        with self.assertRaises(HTTPError):
            self.post("/api/execute", {"selection": selection, "review_token": plan["review_token"]})
        self.assertEqual(len(engine.iter_image_files(self.a)), 3)
        self.assertIsNone(engine.latest_snapshot(self.a))

    def test_desktop_server_accepts_its_own_port_only(self):
        body = json.dumps({}).encode()
        headers = {"Content-Type": "application/json", "Origin": self.url}
        request = Request(self.url + "/api/choose-folder", data=body, headers=headers, method="POST")
        with patch.object(server, "choose_folder", return_value=None):
            with urlopen(request) as response:
                self.assertTrue(json.load(response)["cancelled"])
        headers["Origin"] = "http://example.com"
        request = Request(self.url + "/api/choose-folder", data=body, headers=headers, method="POST")
        with self.assertRaises(HTTPError):
            urlopen(request)


if __name__ == "__main__":
    unittest.main()
