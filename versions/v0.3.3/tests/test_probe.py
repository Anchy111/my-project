import base64
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from navigate_planner.mock_vln import sample
from probe import probe, validate_cache


class ProbeTest(unittest.TestCase):
    def setUp(self):
        self.frame = sample(2, 10)
        self.raw = base64.b64decode(self.frame["image_b64"])
        self.result = self.frame["decision"]
        self.goal = self.frame["instruction"]

    def test_matches(self):
        self.assertEqual(validate_cache(9, self.frame, self.result, self.raw, self.goal)[0], "jpg")

    def test_reject_old_or_unrelated_frame(self):
        for frame in [None, dict(self.frame, ts=9), dict(self.frame, instruction="other"),
                      dict(self.frame, decision=dict(self.result, mode=2)), sample(3, 11)]:
            with self.assertRaises(ValueError):
                validate_cache(9, frame, self.result, self.raw, self.goal)

    @patch("probe.time.sleep")
    @patch("probe.get")
    def test_no_post_when_another_client_updates(self, get, sleep):
        get.side_effect = [{"model_loaded": True}, {"config": {"policy": "traj5"}},
                           self.frame, dict(self.frame, ts=11)]
        image, client = Mock(), Mock()
        image.read_bytes.return_value = self.raw
        with self.assertRaisesRegex(ValueError, "缓存发生变化"):
            probe(client, "unused", image, self.goal, Path("runs"))
        client.post.assert_not_called()
