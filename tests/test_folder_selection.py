import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image
from photo_organizer import engine, server, similarity


class FakeModels:
    def embedding(self, image):
        r, _, b = image.getpixel((0, 0))
        return np.array([1.0, 0.0] if r > b else [0.0, 1.0], dtype=np.float32)

    def aesthetic(self, embedding):
        return float(embedding[0])


def make_photo(path, colour, when=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (16, 16), colour)
    exif = Image.Exif()
    if when is not None:
        exif[36867] = when.strftime("%Y:%m:%d %H:%M:%S")
    image.save(path, exif=exif)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent)
        self.root = Path(self.temp.name)
        self.folder = self.root / "photos"
        self.folder.mkdir()
        self.time = datetime(2024, 4, 2, 10, 0, 0)
        self.state = patch.object(engine, "STATE_DIR", self.root / "state")
        self.state.start()
        self.model = patch.object(similarity, "get_models", return_value=FakeModels())
        self.model.start()

    def tearDown(self):
        self.model.stop()
        self.state.stop()
        self.temp.cleanup()

    def plan(self):
        return similarity.build_review_plan(self.folder)

    def test_group_span_is_at_most_20_minutes_and_undated_are_individual(self):
        make_photo(self.folder / "first.png", (255, 0, 0), self.time)
        make_photo(self.folder / "middle.png", (220, 0, 0), self.time + timedelta(minutes=15))
        make_photo(self.folder / "last.png", (200, 0, 0), self.time + timedelta(minutes=30))
        make_photo(self.folder / "other.png", (0, 0, 255), self.time + timedelta(minutes=2))
        make_photo(self.folder / "undated.png", (230, 0, 0))
        plan = self.plan()
        groups = [group for group in plan["groups"] if group["similar"]]
        self.assertEqual(len(groups), 1)
        self.assertEqual({m["path"] for m in groups[0]["members"]}, {"first.png", "middle.png"})
        self.assertEqual(plan["undated_count"], 1)
        undated = next(g for g in plan["groups"] if g["members"][0]["path"] == "undated.png")
        self.assertTrue(undated["members"][0]["keep"])

    def test_modes_choose_suggested_keep_by_selected_ranking(self):
        make_photo(self.folder / "dark.png", (150, 0, 0), self.time)
        make_photo(self.folder / "light.png", (240, 0, 0), self.time + timedelta(seconds=30))
        with patch.object(similarity, "fast_quality", side_effect=lambda image: image.getpixel((0, 0))[0]), \
             patch.object(FakeModels, "aesthetic", side_effect=[10.0, 1.0]):
            fast = similarity.build_review_plan(self.folder, "fast")
            aesthetic = similarity.build_review_plan(self.folder, "aesthetic")
        self.assertEqual(fast["groups"][0]["members"][0]["path"], "light.png")
        self.assertEqual(aesthetic["groups"][0]["members"][0]["path"], "dark.png")
        self.assertEqual([m["keep"] for m in aesthetic["groups"][0]["members"]], [True, False])

    def test_move_respects_choices_and_collisions_and_undo(self):
        make_photo(self.folder / "nested" / "a.png", (255, 0, 0), self.time)
        make_photo(self.folder / "nested" / "b.png", (220, 0, 0), self.time + timedelta(seconds=5))
        make_photo(self.folder / "nested" / "c.png", (200, 0, 0), self.time + timedelta(seconds=10))
        make_photo(self.folder / "Deleted" / "nested" / "b.png", (0, 0, 255), self.time)
        previous = (self.folder / "Deleted" / "nested" / "b.png").read_bytes()
        plan = self.plan()
        result = similarity.move_reviewed(plan, ["nested/b.png"], self.folder)
        self.assertEqual(result["moved"], 1)
        self.assertTrue((self.folder / "nested" / "a.png").is_file())
        self.assertTrue((self.folder / "nested" / "c.png").is_file())
        self.assertFalse((self.folder / "nested" / "b.png").exists())
        self.assertEqual((self.folder / "Deleted" / "nested" / "b.png").read_bytes(), previous)
        self.assertTrue((self.folder / "Deleted" / "nested" / "b_001.png").is_file())
        self.assertEqual(len(similarity.photo_files(self.folder)), 2)
        self.assertEqual(similarity.undo_last_move(self.folder)["restored"], 1)
        self.assertTrue((self.folder / "nested" / "b.png").exists())
        self.assertEqual((self.folder / "Deleted" / "nested" / "b.png").read_bytes(), previous)

    def test_stale_plan_and_undo_conflict_never_overwrite(self):
        make_photo(self.folder / "a.png", (255, 0, 0), self.time)
        make_photo(self.folder / "b.png", (220, 0, 0), self.time)
        plan = self.plan()
        make_photo(self.folder / "new.png", (0, 0, 255), self.time)
        with self.assertRaisesRegex(ValueError, "changed"):
            similarity.move_reviewed(plan, ["b.png"], self.folder)
        self.assertTrue((self.folder / "b.png").exists())
        plan = self.plan()
        similarity.move_reviewed(plan, ["b.png"], self.folder)
        make_photo(self.folder / "b.png", (0, 0, 255), self.time)
        replacement = (self.folder / "b.png").read_bytes()
        with self.assertRaises(FileExistsError):
            similarity.undo_last_move(self.folder)
        self.assertEqual((self.folder / "b.png").read_bytes(), replacement)
        self.assertTrue((self.folder / "Deleted" / "b.png").exists())

    def test_interrupted_batch_can_undo_successful_moves(self):
        for name in ("a.png", "b.png", "c.png"):
            make_photo(self.folder / name, (255, 0, 0), self.time)
        plan = self.plan()
        original_move = similarity._move_no_replace
        attempts = []

        def fail_second(source, destination, expected):
            attempts.append(source)
            if len(attempts) == 2:
                raise OSError("simulated interruption")
            original_move(source, destination, expected)

        with patch.object(similarity, "_move_no_replace", side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, "1 photo"):
                similarity.move_reviewed(plan, ["a.png", "b.png"], self.folder)
        self.assertFalse((self.folder / "a.png").exists())
        self.assertTrue((self.folder / "b.png").exists())
        self.assertEqual(similarity.undo_last_move(self.folder)["restored"], 1)
        self.assertTrue((self.folder / "a.png").exists())

    def test_unreadable_files_are_reported_and_not_selected(self):
        (self.folder / "broken.jpg").write_bytes(b"not an image")
        plan = self.plan()
        self.assertEqual(plan["unreadable"][0]["path"], "broken.jpg")
        self.assertEqual(plan["groups"], [])
        self.assertTrue((self.folder / "broken.jpg").exists())


class ServerTests(ReviewTests):
    def setUp(self):
        super().setUp()
        self.http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:" + str(self.http.server_port)

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        super().tearDown()

    def post(self, path, data, origin=None):
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        request = Request(self.url + path, data=json.dumps(data).encode(), headers=headers, method="POST")
        with urlopen(request) as response:
            return json.load(response)

    def test_http_review_custom_choices_and_undo(self):
        make_photo(self.folder / "a.png", (255, 0, 0), self.time)
        make_photo(self.folder / "b.png", (220, 0, 0), self.time + timedelta(seconds=5))
        with patch.object(server, "choose_folder", return_value=self.folder):
            selection = self.post("/api/choose-folder", {})["selection"]
        with urlopen(self.url + "/api/plan?selection=" + selection) as response:
            plan = json.load(response)
        result = self.post("/api/execute", {"selection": selection, "review_token": plan["review_token"], "delete": ["a.png"]})
        self.assertEqual(result["moved"], 1)
        self.assertTrue((self.folder / "b.png").exists())
        self.assertEqual(self.post("/api/restore", {"selection": selection})["restored"], 1)
        self.assertTrue((self.folder / "a.png").exists())

    def test_desktop_server_accepts_its_own_port_only(self):
        with patch.object(server, "choose_folder", return_value=None):
            self.assertTrue(self.post("/api/choose-folder", {}, self.url)["cancelled"])
        with self.assertRaises(HTTPError):
            self.post("/api/choose-folder", {}, "http://example.com")


if __name__ == "__main__":
    unittest.main()
