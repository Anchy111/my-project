import json
import shutil
import unittest
from unittest.mock import Mock
from uuid import uuid4

from navigate_planner.agent import DEMO_GOAL, run_session
from navigate_planner.journal import read_events
from navigate_planner.llm_api import ROOT
from navigate_planner.models import State
from navigate_planner.qwen_demo import make_sign


def answer(**data):
    return {"content": json.dumps(data)}, {"total_tokens": 10}


def tool(name, **args):
    fn = {"name": name, "arguments": json.dumps(args)}
    return {"tool_calls": [{"type": "function", "id": "t", "function": fn}]}, {"total_tokens": 5}


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / "runs" / uuid4().hex
        self.root.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root)
        self.plan = answer(instruction="Walk past room 301. Stop outside room 302.")

    def session(self, *answers, photos=None):
        ask = Mock(side_effect=[self.plan, *answers])
        state = run_session(DEMO_GOAL, self.root, demo=photos is None, ask=ask,
                            read=Mock(side_effect=photos), emit=lambda s: None)
        path, = self.root.glob("*/events.jsonl")
        self.rows = list(read_events(path))
        self.summary = json.loads(path.with_name("summary.json").read_text(encoding="utf-8"))
        self.assertEqual(self.summary["state"], state.value)
        return state

    def test_two_rounds(self):
        correction = "Return to room 302. Stop outside the door."
        result = self.session(tool("read_journey_log"), tool("get_frames", ids=[1, 2]),
                              answer(verdict="INCORRECT", current_id=3, observation="303",
                                     next_instruction=correction),
                              answer(verdict="CORRECT", current_id=4, observation="302"))
        self.assertEqual(result, State.COMPLETED)
        self.assertEqual(self.summary["instructions"][1], correction)
        self.assertEqual(self.rows[3]["data"]["frames"], [1, 2, 3])
        self.assertEqual(self.summary["reported_tokens"], 40)

    def test_bad_reply(self):
        state = self.session(answer(verdict="CORRECT", current_id=1, observation="迟到"))
        self.assertEqual(state, State.MANUAL_REVIEW)
        self.assertEqual(self.summary["rounds"], 1)

    def test_custom_recheck(self):
        a, b = self.root / "a.png", self.root / "b.png"
        make_sign(a, 301)
        make_sign(b, 302)
        state = self.session(answer(verdict="UNCERTAIN", current_id=1, observation="模糊"),
                             answer(verdict="CORRECT", current_id=2, observation="302"),
                             photos=["", str(a), str(a), str(b)])
        self.assertEqual(state, State.COMPLETED)
        self.assertEqual(self.summary["rounds"], 1)
        self.assertEqual(self.rows[-1]["kind"], "recheck")

    def test_custom_cancel(self):
        self.assertEqual(self.session(photos=["", ""]), State.CANCELLED)
