import io
import json
import shutil
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from uuid import uuid4

from navigate_planner.journal import Journal, read_events
from navigate_planner.replay import SCENARIOS, load_scenario, main, replay


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.root = SCENARIOS.parent / "runs" / f"test-{uuid4().hex}"
        self.root.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root)

    def trace(self, name):
        task, events, expected = load_scenario(SCENARIOS / f"{name}.json")
        journal = Journal(self.root)
        result = replay(task, events, journal, emit=lambda line: None)
        self.assertEqual(result.state.value, expected["state"])
        self.assertEqual(result.round_id, expected["rounds"])
        rows = list(read_events(journal.path))
        self.assertEqual(len(rows), len(events))
        return rows

    def test_all_fixtures_and_action_counts(self):
        for name, state, rounds, verifies in [
            ("direct", "COMPLETED", 1, 1),
            ("wrong_door", "COMPLETED", 2, 2),
            ("uncertain", "MANUAL_REVIEW", 1, 1),
            ("cancel", "CANCELLED", 1, 0),
            ("late_events", "COMPLETED", 2, 2),
            ("retry_limit", "RETRY_LIMIT", 3, 3),
            ("stop_timeout", "STOP_UNCONFIRMED", 1, 0),
        ]:
            with self.subTest(name=name):
                rows = self.trace(name)
                commands = [row["command"] for row in rows]
                self.assertEqual(rows[-1]["after"], state)
                self.assertEqual(commands.count("start_navigation"), rounds)
                self.assertEqual(commands.count("request_stop"), rounds)
                self.assertEqual(commands.count("verify"), verifies)
                ids = [r["action_id"] for r in rows if r["command"]]
                self.assertEqual(len(ids), len(set(ids)))

    def test_late_events_are_audited(self):
        rows = self.trace("late_events")
        ignored = [r for r in rows if r["ignored"]]
        self.assertEqual([r["reason"] for r in ignored], ["重复事件", "轮次不匹配", "轮次不匹配"])
        self.assertTrue(all(r["command"] is None for r in ignored))

    def test_reproducible_history(self):
        first = self.trace("wrong_door")
        second = self.trace("wrong_door")
        self.assertEqual(len(list(self.root.iterdir())), 2)
        for row in first + second:
            self.assertTrue(row.pop("time"))
        self.assertEqual(first, second)
        self.assertIn("不要进入", first[0]["data"]["goal"])
        self.assertNotEqual(first[0]["instruction"], first[-1]["instruction"])
        self.assertIn("返回", first[-1]["instruction"])

    def test_default_cli_and_frame_lookup(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--output", str(self.root)]), 0)
        path, = self.root.glob("*/events.jsonl")
        row, = read_events(path, frame_id=430)
        self.assertEqual(row["data"]["verdict"], "INCORRECT")
        self.assertEqual(row["round_id"], 1)
        self.assertEqual(row["active_round"], 2)

    def test_incomplete_scenario_cannot_pass(self):
        path = self.root / "incomplete.json"
        spec = json.loads((SCENARIOS / "direct.json").read_text(encoding="utf-8"))
        spec["events"] = spec["events"][:1]
        path.write_text(json.dumps(spec), encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([str(path), "--output", str(self.root)]), 1)
