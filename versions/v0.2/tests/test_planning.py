import unittest
from unittest.mock import Mock

from navigate_planner.plan import plan
from navigate_planner.examples import LIBRARY, select_examples
from navigate_planner.prompts import check_instruction, schema, system_prompt
import json


class PlanningTest(unittest.TestCase):
    def test_plan(self):
        ask = Mock(return_value=({"content": '{"instruction":"Turn right, go to the blue chair."}'}, {}))
        self.assertEqual(plan("右转到蓝椅子", ask)[0], "Turn right, go to the blue chair.")
        self.assertEqual(ask.call_args.args[0][-1]["content"], "右转到蓝椅子")

    def test_invalid(self):
        for value in ["右转", "go left\nstop", "Move(1)", "", None, "Go.. Wait.", "get_frames", 'Go to "B']:
            with self.assertRaises(ValueError):
                check_instruction(value)

    def test_historical_style(self):
        text = 'Walk straight,turn left.Go to door "B".  Stop outside.'
        self.assertEqual(check_instruction(text),
                         'Walk straight, turn left. Go to door "B". Stop outside.')

    def test_library(self):
        rows = json.loads(LIBRARY.read_text(encoding="utf-8"))
        self.assertEqual(len({r["episode_id"] for r in rows}), 28)
        for row in rows:
            self.assertEqual(row["success"], 1)
            check_instruction(row["episode_instruction"])

    def test_bilingual_examples_and_scope(self):
        goal = "右转，走到蓝色椅子前"
        choices = select_examples(goal)
        self.assertTrue(choices)
        self.assertEqual(choices, select_examples("Turn right, go to the blue chair."))
        self.assertLessEqual(len(choices), 3)
        self.assertTrue(all("chair" in s.lower() for s in choices))
        for phase in ("planner", "verifier"):
            self.assertIn(choices[0], system_prompt(phase, goal))
        self.assertEqual(select_examples("寻找紫色机器人"), [])
        self.assertEqual(select_examples("向左转"), [])

    def test_clarify(self):
        ask = Mock(return_value=({"content": '{"instruction":null,"question":"哪把椅子？"}'}, {}))
        with self.assertRaisesRegex(ValueError, "哪把椅子"):
            plan("过去", ask)

    def test_dynamic_schema(self):
        frames = schema("get_frames", {5, 2})
        ids = frames["function"]["parameters"]["properties"]["ids"]
        self.assertEqual(ids["items"]["enum"], [2, 5])
