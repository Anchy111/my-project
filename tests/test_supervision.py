import io
import json
import unittest
from unittest.mock import Mock

from nav_planner.qwen import Call, Qwen, Reply, ModelError
from nav_planner.supervision import Supervisor
from nav_planner.tools import door_instruction
from nav_replay.events import Recording
from nav_replay.sources import ROOT


VALID = "approach the brown wooden door and stop before entering it"


def exercise():
    archive = Recording("sync")
    for i in range(1, 16):
        archive.images[i] = f"data:image/jpeg;base64,{i}"
        archive.emit("go2", "evidence.received", dict(frame_id=i, pose=dict(x=i, y=0, yaw=0),
                     segment=1, epoch=0, gap_ms=5, reference=["odom","base"], camera_stamp=i, reason="estimated"))
    cfg = json.loads((ROOT/"versions/v0.6.1/supervision.json").read_text(encoding="utf8"))
    s = Supervisor(Qwen("test",6),archive,io.StringIO(),cfg)
    s.origin = 0
    return s


class SupervisionTests(unittest.TestCase):
    def test_constraints(self):
        self.assertEqual(door_instruction(VALID), VALID)
        for text in ("go to the brown wooden door", VALID+" then enter", VALID.replace("brown","blue"),
                     "do not "+VALID, "move forward", "go through the brown wooden door"):
            with self.assertRaises(ValueError):
                door_instruction(text)

    def test_closed_loop(self):
        s = exercise()
        for i in range(5):
            s.frame(i,i)
        executor = Mock()
        s.submit(executor)
        self.assertEqual(len(executor.submit.call_args.args[1][1]["content"]), 11)
        start = Call("start","start_vln",json.dumps(dict(instruction=VALID)))
        s.receive(Reply("",(start,),{}),1)
        active = s.tools.vln.active
        self.assertTrue(active)
        for i in range(5,10):
            s.frame(i,i)
        s.submit(executor)
        stop = Call("stop","stop_vln",json.dumps(dict(operation_id=active)))
        s.receive(Reply("",(stop,),{}),1)
        self.assertIsNone(s.tools.vln.active)
        for i in range(10,15):
            s.frame(i,i)
        s.submit(executor)
        self.assertNotIn("start_vln",str(s.allowed))
        with self.assertRaises(ModelError):
            s.receive(Reply("",(stop,),{}),1)

    def test_backpressure_and_stale(self):
        s = exercise()
        for i in range(10):
            s.frame(i,i)
        self.assertEqual(s.pending["end"],10)
        self.assertIn("inspection.skipped",s.journal.getvalue())
        s.submit(Mock())
        s.receive(Reply("",(Call("start","start_vln",json.dumps(dict(instruction=VALID))),),{}),7)
        self.assertIsNone(s.tools.vln.active)
        self.assertIn("inspection.discarded",s.journal.getvalue())

    def test_bad_instruction_not_sent(self):
        s = exercise()
        result = s.invoke(Call("bad","start_vln",'{"instruction":"go to the brown wooden door"}'))
        self.assertIn("error",result)
        self.assertNotIn("navigation.started",s.journal.getvalue())

    def test_text_is_not_a_tool_and_wrong_operation_is_stale(self):
        s = exercise()
        for i in range(5):
            s.frame(i,i)
        s.submit(Mock())
        s.receive(Reply('{"tool_calls":["start_vln"]}',(),{}),1)
        self.assertIsNone(s.tools.vln.active)
        self.assertNotIn("tool.requested",s.journal.getvalue())
        current = s.tools.vln.start(VALID, s.navigation)
        s.receive(Reply("late",(),{}),1)
        self.assertIn("inspection.discarded",s.journal.getvalue())
        self.assertEqual(s.tools.vln.active, current["operation_id"])

    def test_simulated_timeout(self):
        from concurrent.futures import Future
        s = exercise()
        s.tools.vln.start(VALID,s.navigation)
        s.job = Future()
        s.job.set_exception(ModelError("timeout"))
        s.poll(None)
        self.assertTrue(s.blocked)
        self.assertIsNone(s.tools.vln.active)
        self.assertIn("planner.failed",s.journal.getvalue())
