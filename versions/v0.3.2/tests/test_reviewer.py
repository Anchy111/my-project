import json
import shutil
import unittest
from unittest.mock import Mock
from uuid import uuid4

from navigate_planner.llm_api import ROOT
from navigate_planner.memory_eval import evaluate
from navigate_planner.qwen_demo import make_sign
from navigate_planner.reviewer import Journey, review


def call(name, args):
    fn = {"name": name, "arguments": json.dumps(args)}
    return {"tool_calls": [{"id": name, "type": "function", "function": fn}]}, {}


def answer(frame=3):
    return {"content": json.dumps({"verdict": "CORRECT", "current_id": frame,
                                   "observation": "停在 303"})}, {}


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / "runs" / uuid4().hex
        self.root.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root)
        paths = {i: self.root / f"{i}.png" for i in (1, 2, 3)}
        for i, path in paths.items():
            make_sign(path, i + 300)
        self.memory = Journey(self.root / "journey.jsonl", paths)
        self.memory.write_journey_log("仅记录了第二帧", [2])
        self.trace = {"tools": [], "usage": []}

    def run_review(self, *messages, enabled=True):
        return review("303", 3, self.memory, use_memory=enabled, trace=self.trace,
                      ask=Mock(side_effect=messages))

    def test_direct_answer(self):
        _, ids = self.run_review(answer())
        self.assertEqual(ids, [3])
        self.assertFalse(self.trace["tools"])

    def test_dynamic_history(self):
        _, ids = self.run_review(call("read_journey_log", {}), call("get_frames", {"ids": [2]}),
                                 answer())
        self.assertEqual(ids, [2, 3])
        self.assertEqual(len(self.trace["usage"]), 3)

    def test_reject_unknown_unlogged_or_current_frames(self):
        for i in [1, 3, 9, "secret", True]:
            with self.assertRaises(ValueError):
                self.run_review(call("read_journey_log", {}), call("get_frames", {"ids": [i]}))

    def test_reject_disabled_or_unregistered_tools(self):
        with self.assertRaises(ValueError):
            self.run_review(call("read_journey_log", {}), enabled=False)
        with self.assertRaises(ValueError):
            self.run_review(call("move", {}))
        with self.assertRaises(ValueError):
            self.run_review(call("read_journey_log", {"path": ".env"}))

    def test_reject_repeat_tool_and_stale_frame(self):
        with self.assertRaises(ValueError):
            self.run_review(call("read_journey_log", {}), call("read_journey_log", {}))
        with self.assertRaises(ValueError):
            self.run_review(answer(1))

    def test_evaluation_logs_without_motion(self):
        def reviewer(goal, current, memory, *, use_memory, trace):
            trace["usage"].append({"total_tokens": 15})
            return {"verdict": "CORRECT", "observation": "看到302"}, [current]
        row = evaluate(self.root, "visible", True, reviewer)
        self.assertEqual(row["state"], "COMPLETED")
        self.assertEqual(row["tokens"], 15)
        log = (self.root / row["log"]).with_name("journey.jsonl")
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 2)
