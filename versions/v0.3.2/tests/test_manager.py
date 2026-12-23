import unittest

from navigate_planner.manager import TaskManager
from navigate_planner.models import Event, State, Task


class ManagerTest(unittest.TestCase):
    def setUp(self):
        self.manager = TaskManager(Task("t", "停在 302 门外", "找到 302"))
        self.index = 0
        self.send("start")

    def send(self, kind, **data):
        self.index += 1
        event = Event("t", self.manager.round_id, str(self.index), kind, "test", data)
        return self.manager.handle(event)

    def stop(self):
        self.send("navigation_end")
        self.send("stopped")
        self.assertEqual(self.manager.state, State.VERIFYING)

    def test_stop_required_before_verification(self):
        self.assertTrue(self.send("stopped").ignored)
        self.assertEqual(self.send("navigation_end").command, "request_stop")
        self.assertTrue(self.send("verdict", verdict="CORRECT", frames=[3]).ignored)
        self.assertEqual(self.manager.state, State.STOPPING)
        self.assertEqual(self.send("stopped").command, "verify")

    def test_other_task_and_future_round_do_not_stop_active_round(self):
        for task_id, number in [("other", 1), ("t", 2)]:
            event = Event(task_id, number, "end", "navigation_end", "test")
            self.assertTrue(self.manager.handle(event).ignored)
        self.assertEqual(self.manager.state, State.NAVIGATING)

    def test_cancel_while_stopping_does_not_repeat_request(self):
        self.send("navigation_end")
        self.assertIsNone(self.send("cancel").command)
        self.assertEqual(self.manager.state, State.STOPPING)
        self.assertEqual(self.send("stopped").after, State.CANCELLED)

    def test_cancel_without_stop_confirmation(self):
        self.assertEqual(self.send("cancel").command, "request_stop")
        self.assertEqual(self.send("stop_timeout").after, State.STOP_UNCONFIRMED)

    def test_cancel_while_verifying(self):
        self.stop()
        self.assertEqual(self.send("cancel").after, State.CANCELLED)
        self.assertTrue(self.send("verdict", verdict="CORRECT", frames=[5]).ignored)

    def test_recheck_after_new_frame(self):
        self.stop()
        self.assertEqual(self.send("verdict", verdict="UNCERTAIN", frames=[1]).command, "capture")
        self.assertTrue(self.send("verdict", verdict="CORRECT", frames=[1]).ignored)
        self.assertEqual(self.send("recheck", verdict="CORRECT", frames=[1, 2]).after, State.COMPLETED)
        self.assertEqual(self.manager.round_id, 1)

    def test_same_frame_is_not_new_evidence(self):
        self.stop()
        self.send("verdict", verdict="UNCERTAIN", frames=[5])
        self.assertEqual(self.send("recheck", verdict="CORRECT", frames=[5]).after, State.MANUAL_REVIEW)

    def test_missing_prompt_cannot_trigger_retry(self):
        self.stop()
        change = self.send("verdict", verdict="INCORRECT", frames=[1], next_instruction="  ")
        self.assertEqual(change.after, State.MANUAL_REVIEW)
        self.assertIsNone(change.command)

    def test_missing_frames_cannot_complete(self):
        self.stop()
        self.assertEqual(self.send("verdict", verdict="CORRECT").after, State.MANUAL_REVIEW)

    def test_no_retries_allowed(self):
        self.manager = TaskManager(Task("t", "停在 302 门外", "找 302", 0))
        self.send("start")
        self.stop()
        result = self.send("verdict", verdict="INCORRECT", frames=[1], next_instruction="返回")
        self.assertEqual(result.after, State.RETRY_LIMIT)
        self.assertIsNone(result.command)

    def test_invalid_budget(self):
        with self.assertRaises(ValueError):
            Task("t", "停在门外", "找 302", -1)
