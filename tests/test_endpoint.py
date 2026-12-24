import io
import json
import unittest

from nav_planner.endpoint import Endpoint, Stop, checked_route, decision, fresh_motion, routes
from nav_planner.qwen import Qwen
from nav_planner.tools import SimulatedVLN
from nav_replay.events import Recording
from nav_replay.sources import ROOT


def fixture():
    archive = Recording("sync")
    for i in range(86,151):
        archive.images[i] = f"data:image/jpeg;base64,sample{i}"
        archive.emit("go2","evidence.received",dict(frame_id=i, reference=["odom","base"], reason="estimated",
                     segment=1,epoch=1,gap_ms=8,camera_stamp=i,pose=dict(x=.3 if i>140 else 0,y=0,yaw=0)))
    return archive


def mock_api(body, timeout):
    content = body["messages"][1]["content"]
    request = json.loads(content[0]["text"])
    if "allowed" in request:
        result = dict(instruction=request["allowed"][0], reason="换指令")
    else:
        i = request["frame_id"]
        verdict = {89:"WRONG_TARGET",92:"WRONG_TARGET",116:"NEED_EVIDENCE",117:"NEED_EVIDENCE",
                   144:"TOO_FAR",148:"TOO_FAR"}.get(i,"ARRIVED")
        result = dict(frame_id=i,verdict=verdict,reason="test",outside=True)
    return dict(choices=[dict(finish_reason="stop",message=dict(role="assistant",content=json.dumps(result)))])


class AcceptanceTests(unittest.TestCase):
    def setup_run(self, api=mock_api):
        cfg = json.loads((ROOT/"versions/v0.6.1/endpoint.json").read_text(encoding="utf8"))
        return Endpoint(Qwen("test",5,api),fixture(),io.StringIO(),cfg)

    def test_matrix(self):
        s = self.setup_run()
        self.assertEqual(s.play(),["accepted","unresolved","unresolved","insufficient"])
        events = s.run.events
        self.assertEqual(sum(e["type"]=="navigation.started" for e in events),6)
        self.assertEqual(sum(e["type"]=="evidence.requested" for e in events),1)
        for e in events:
            if e["type"]=="verifier.requested":
                types = [x["type"] for x in events[:e["sequence"]] if x["operation_id"]==e["operation_id"]]
                self.assertLess(types.index("navigation.completed"),types.index("robot.stopped"))
                self.assertLess(types.index("robot.stopped"),types.index("evidence.received"))

    def test_success_only_after_fresh_second_attempt(self):
        s = self.setup_run()
        s.cfg["cases"] = [dict(target="single", label="synthetic", frames=[89,91])]
        self.assertEqual(s.play(), ["accepted"])
        starts = [e["operation_id"] for e in s.run.events if e["type"] == "navigation.started"]
        self.assertEqual(len(set(starts)), 2)
        done = [e for e in s.run.events if e["type"] == "task.completed"]
        self.assertEqual([e["operation_id"] for e in done], [starts[1]])

    def test_restore_both_reference_and_evidence(self):
        from unittest.mock import patch
        from pathlib import Path
        from nav_replay.review import restore
        s = self.setup_run()
        s.play()
        s.journal.seek(0)
        with patch.object(Path, "open", return_value=s.journal), patch("nav_replay.review.load", return_value=s.archive):
            report = restore([Path("events.jsonl")])["endpoint"]
        self.assertEqual(report.images, s.run.images)
        self.assertEqual(report.events, s.run.events)

    def test_no_stale_or_moving_frame(self):
        s = self.setup_run()
        for stop in (Stop("old",89,True),Stop("now",90,True),Stop("now",89,False)):
            with self.assertRaises(ValueError):
                fresh_motion(s.rows,90,stop,"now",0)
        with self.assertRaises(ValueError):
            fresh_motion(s.rows,141,Stop("now",140,True),"now",0)

    def test_cancelled_cannot_complete(self):
        vln = SimulatedVLN()
        op = vln.start("test",lambda *args:None)["operation_id"]
        vln.cancel(op,lambda *args:None)
        with self.assertRaises(ValueError):
            vln.complete(op,lambda *args:None)

    def test_position_and_refusal(self):
        result = dict(verdict="ARRIVED",outside=True,frame_id=91,reason="ok")
        self.assertEqual(decision(result,91,.3,.15),"TOO_FAR")
        self.assertEqual(decision(dict(result,outside=False),91,0,.15),"NEED_EVIDENCE")
        with self.assertRaises(ValueError):
            decision(result,92,0,.15)

    def test_no_api_if_unconfirmed(self):
        s = self.setup_run(lambda *args:self.fail("模型不应启动"))
        s.rows[89]["pose"]["x"] = 1
        s.cfg["cases"] = s.cfg["cases"][:1]
        self.assertEqual(s.play(),["blocked"])
        self.assertIn("robot.stop_unconfirmed",s.journal.getvalue())

    def test_invalid_correction(self):
        for text in [routes("single")[0],"go to the brown wooden door",routes("double")[0]]:
            with self.assertRaises(ValueError):
                checked_route("single",text,routes("single")[0])

    def test_timeout_never_accepts(self):
        def timeout(*args):
            raise TimeoutError()
        s = self.setup_run(timeout)
        self.assertEqual(s.play(),["blocked"]*4)
        self.assertNotIn("task.completed",s.journal.getvalue())
