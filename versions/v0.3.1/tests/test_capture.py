import base64
import json
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import requests

from navigate_planner.capture import capture, get, load_history, records
from navigate_planner.gallery import gallery
from navigate_planner.mock_vln import mock_server, sample


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1] / "runs" / uuid4().hex
        self.root.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root)
        self.frame = sample(0, 10)

    def collect(self, frames):
        with mock_server(frames) as (url, seen):
            result = capture(url, self.root, polls=len(frames), interval=0,
                             simulated=True, emit=lambda _: None)
        self.assertEqual(seen, ["/health", "/config"] + ["/frame"] * len(frames))
        return result

    def test_wait_duplicate_and_same_pixels_new_decision(self):
        folder, stats = self.collect([(503, {"error": "no frame yet"}), (200, self.frame),
                                      (200, self.frame), (200, dict(self.frame, ts=11))])
        self.assertEqual([stats[k] for k in ("waiting", "duplicates", "saved", "errors")], [1, 1, 2, 0])
        rows = list(records(folder))
        self.assertEqual([r["ts"] for r in rows], [10, 11])
        self.assertEqual(rows[0]["decision"], self.frame["decision"])
        self.assertEqual((folder / rows[0]["image"]).read_bytes(), base64.b64decode(self.frame["image_b64"]))
        self.assertEqual(json.loads((folder / "session.json").read_text(encoding="utf-8")), stats)
        memory = load_history(folder)
        self.assertEqual(memory.read_journey_log()[-1]["frames"], [2])
        self.assertTrue(memory.frames[2].is_file())

    def test_bad_frames_do_not_poison_cache(self):
        folder, stats = self.collect([
            (500, {"error": "server error"}),
            (200, dict(self.frame, image_b64="invalid!")),
            (200, dict(self.frame, image_b64="YWJj")),
            (200, dict(self.frame, decision={"waypoints": []})),
            (200, dict(self.frame, ts=None)), (200, self.frame)])
        self.assertEqual(stats["errors"], 5)
        self.assertEqual(len(list(records(folder))), 1)
        self.assertTrue((folder / "system.log").exists())

    def test_timeout_recovery(self):
        with patch("navigate_planner.capture.get", side_effect=[
            {"model_loaded": True}, {"config": {"policy": "traj5"}},
            requests.Timeout(), self.frame
        ]):
            _, stats = capture("unused", self.root, polls=2, interval=0,
                               simulated=True, emit=lambda _: None)
        self.assertEqual((stats["errors"], stats["saved"]), (1, 1))

    def test_read_only(self):
        for route in ["/navigate", "/reset"]:
            with self.assertRaises(ValueError):
                get(None, "", route)

    def test_detect_modified_file(self):
        folder, _ = self.collect([(200, self.frame)])
        (folder / "frames/000001.jpg").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            list(records(folder))

    def test_safe_local_preview(self):
        folder, stats = self.collect([(200, dict(self.frame, instruction="<script>1</script>"))])
        html = gallery(folder, stats).read_text(encoding="utf-8")
        self.assertNotIn("<script>", html)
        self.assertIn("frames/000001.jpg", html)

    def test_not_loaded(self):
        with patch("navigate_planner.capture.get", return_value={"model_loaded": False}):
            with self.assertRaises(ValueError):
                capture("unused", self.root, polls=1, interval=0, simulated=True)
