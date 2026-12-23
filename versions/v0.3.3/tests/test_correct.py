import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from correct import loop
from navigate_planner.capture import records
from probe import probe


class CorrectionTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.review = dict(verdict="REVIEW", reason="turn", need_rewrite=True,
                           suggested_instruction="Walk toward the door and stop.")
        self.ask = Mock(return_value=(self.review, {}))

    def infer(self, text, previous):
        return Path("probe"), dict(instruction=text, sha256="same",
            decision=dict(waypoints=[[1, 0, 0]]*5, stop_prob=0.01, mode=0))

    def log(self, event, **data):
        self.events.append((event, data))

    def run_case(self, retries=1):
        return loop("停下", "Go to the door and stop.", self.infer, self.ask, retries, self.log)

    def test_limit(self):
        self.assertEqual(self.run_case(), "RETRY_LIMIT")
        self.assertEqual(self.ask.call_count, 2)

    def test_repeat(self):
        self.review["suggested_instruction"] = "Go to the door and stop"
        self.assertEqual(self.run_case(), "REPEATED_INSTRUCTION")
        self.assertEqual(self.ask.call_count, 1)

    def test_no_retry(self):
        self.assertEqual(self.run_case(0), "RETRY_LIMIT")
        self.assertEqual(self.ask.call_count, 1)

    def test_consistent(self):
        self.ask.return_value = (dict(verdict="CONSISTENT", need_rewrite=False), {})
        self.assertEqual(self.run_case(), "CONSISTENT")
        self.assertEqual(self.ask.call_count, 1)

    def test_invalid(self):
        self.review["need_rewrite"] = "false"
        with self.assertRaises(ValueError):
            self.run_case()

    def test_conflict(self):
        self.ask.side_effect = [(self.review, {}), (dict(verdict="CONSISTENT", need_rewrite=False), {})]
        self.assertEqual(self.run_case(), "MANUAL_REVIEW")
        self.assertEqual(self.events[-1][0], "conflict")

    @patch("probe.get")
    def test_changed_cache(self, get):
        from navigate_planner.mock_vln import sample
        import base64
        frame = sample(2, 11)
        get.side_effect = [{"model_loaded": True}, {"config": {"policy": "traj5"}}, frame]
        image, client = Mock(), Mock()
        image.read_bytes.return_value = base64.b64decode(frame["image_b64"])
        with self.assertRaises(ValueError):
            probe(client, "unused", image, "Go.", Path("runs"), 10, previous_row={"ts": 10})
        client.post.assert_not_called()

    def test_real_replay(self):
        root = Path(__file__).resolve().parents[2] / "v0.3.2/runs"
        folders = [root / name for name in ("probe-17b33ae425", "probe-b4bbe27ee4")]
        if not all(f.exists() for f in folders):
            self.skipTest("本地实验数据未随代码发布")
        data = json.loads((folders[0]/"joint.json").read_text(encoding="utf-8"))
        def replay(text, previous):
            folder = folders[int(previous is not None)]
            return folder, next(records(folder))
        self.ask.side_effect = [(data["review"], {}), (dict(verdict="REVIEW", need_rewrite=False), {})]
        status = loop(data["goal"], data["instruction"], replay, self.ask, 1, self.log)
        self.assertEqual(status, "MANUAL_REVIEW")
        self.assertEqual(self.events[4][1]["delta"]["x_cm"], 16.74)
