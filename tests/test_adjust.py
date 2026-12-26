import hashlib
import io
import json
import unittest

from nav_planner.adjust import AdjustmentTrial,configuration
from nav_planner.motion_tools import Command,Limits,Pose,SimulatedMotion
from nav_planner.qwen import Qwen,Call
from nav_planner.traj5 import Traj5
from nav_replay.events import Recording
from nav_replay.report import render
from test_loop import DynamicService
from test_retrieval import tool_reply,call
from test_shadow import JPEG


class MotionTests(unittest.TestCase):
    def setUp(self):
        self.limits=Limits(30,.25)
        self.sim=SimulatedMotion(Pose(0,0,90),self.limits)

    def test_projection_stop_and_repetition(self):
        move=Command("move_forward",.2,"test")
        first=self.sim.execute("a",move)
        self.assertEqual(first,self.sim.execute("a",move))
        self.assertAlmostEqual(self.sim.pose.y,.2)
        self.assertAlmostEqual(self.sim.pose.x,0)
        with self.assertRaises(ValueError):
            self.sim.execute("a",Command("turn_relative",20,"test"))
        turn=self.sim.execute("b",Command("turn_relative",-30,"test"))
        self.assertEqual(turn["after"]["yaw_deg"],60)
        stop=self.sim.execute("c",Command("stop_motion",0,"test"))
        self.assertEqual(stop["before"],stop["after"])
        self.assertFalse(stop["motion_sent"])

    def test_wrap(self):
        sim=SimulatedMotion(Pose(0,0,175),self.limits)
        sim.execute("turn",Command("turn_relative",10,"test"))
        self.assertEqual(sim.pose.yaw_deg,-175)

    def test_bad_parameters(self):
        for i in [0,31,-31,True,"5",None,float("inf"),float("nan")]:
            with self.assertRaises(ValueError):
                self.limits.parse(call("x","turn_relative",angle_deg=i,reason="test"))
        for item in [call("x","move_forward",distance_m=-.1,reason="test"),
                     call("x","move_forward",distance_m=.26,reason="test"),
                     call("x","stop_motion",reason="test",speed=2),
                     call("x","unknown",reason="test"),
                     Call("x","turn_relative",'{"angle_deg":1,"angle_deg":2,"reason":"a"}')]:
            with self.assertRaises(ValueError):
                self.limits.parse(item)


class TrialTests(unittest.TestCase):
    def play(self,actions):
        self.sent=[]
        def transport(body,timeout):
            self.sent.append(body)
            if body.get("tools"):
                return tool_reply(*actions.pop(0))
            return tool_reply()
        cfg=configuration()
        cfg["sha256"]=hashlib.sha256(JPEG).hexdigest()
        journal=io.StringIO()
        self.runlog=Recording("test")
        trial=AdjustmentTrial(self.runlog,cfg,Qwen("test",5,transport),
                              Traj5(DynamicService([.1,.2])),journal)
        result=trial.play(Pose(0,0,-30),dict(forward_m=0),JPEG,None)
        self.assertNotIn("data:image",journal.getvalue())
        self.assertIn("adjust.finished",render({"adjust":self.runlog}))
        return result

    def test_choice_and_feedback(self):
        turn=call("a","turn_relative",angle_deg=15,reason="test")
        self.assertEqual(self.play([[],[turn],[turn]]),["no_call","adjusted","adjusted"])
        self.assertEqual(len(self.sent),5)
        for i in [0,1,3]:
            user=self.sent[i]["messages"][1]["content"]
            self.assertNotIn("instruction",user[0]["text"])
            self.assertEqual(json.loads(user[0]["text"])["trajectory"] is None,i==0)
        for i in [2,4]:
            self.assertNotIn("tools",self.sent[i])
            msg=self.sent[i]["messages"][-2]
            self.assertEqual(msg["tool_call_id"],"a")
            self.assertEqual(json.loads(msg["content"])["after"]["yaw_deg"],-15)

    def test_batch_rejected(self):
        turn=call("a","turn_relative",angle_deg=15,reason="test")
        self.assertEqual(self.play([[turn,call("b","stop_motion",reason="test")],
                                    [call("c","stop_motion",reason="test")],[]]),
                         ["rejected","stop","no_call"])
        self.assertEqual(sum(e["type"]=="tool.completed" for e in self.runlog.events),1)

