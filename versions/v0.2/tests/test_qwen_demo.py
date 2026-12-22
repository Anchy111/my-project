import json
import unittest
from unittest.mock import patch

from navigate_planner.manager import TaskManager
from navigate_planner.models import Task, State, Event
from navigate_planner.qwen_demo import frame_ids, review_with_history


def call(ids):
    return {"type": "function", "id": "demo", "function": {
        "name": "get_frames", "arguments": json.dumps({"ids": ids})}}


class DemoTest(unittest.TestCase):
    def test_only_history(self):
        self.assertEqual(frame_ids(call([2, 1])), [1, 2])
        for ids in ([], [3], [True], ["../.env"], [1, 1, 2]):
            with self.assertRaises(ValueError):
                frame_ids(call(ids))

    def test_unknown_tool(self):
        tool = call([1])
        tool["function"]["name"] = "move"
        with self.assertRaises(ValueError):
            frame_ids(tool)

    @patch("navigate_planner.qwen_demo.prepare", return_value={})
    @patch("navigate_planner.qwen_demo.image_part", side_effect=lambda req, path: path)
    @patch("navigate_planner.qwen_demo.chat")
    def test_frame_order(self, chat, image, prepare):
        chat.side_effect = [({"tool_calls": [call([2, 1])]}, {}),
                            ({"content": "{}"}, {})]
        _, ids = review_with_history({"goal": "302"}, {1: "A", 2: "B", 3: "C"}, [])
        self.assertEqual(ids, [1, 2, 3])
        messages = chat.call_args.args[0]
        self.assertEqual(messages[-2]["tool_call_id"], "demo")
        self.assertEqual(messages[-1]["content"][1::2], ["A", "B", "C"])

    def test_failed_check_blocks_motion(self):
        manager = TaskManager(Task("t", "302", "寻找 302"))
        for kind in ("start", "navigation_end", "stopped", "verdict"):
            change = manager.handle(Event("t", manager.round_id, kind, kind, "test",
                                          {"error": "invalid_response"}))
        self.assertEqual(change.after, State.MANUAL_REVIEW)
        self.assertIsNone(change.command)
