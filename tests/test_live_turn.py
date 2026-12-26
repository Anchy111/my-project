import base64
import json
from pathlib import Path
import runpy
import struct
from tempfile import TemporaryDirectory
import unittest

from nav_planner.go2_adapter import action_for
from nav_planner.live_turn import trial
from nav_planner.motion_tools import Command
from nav_planner.qwen import Qwen
from nav_replay.sources import ROOT

agent = runpy.run_path(str(ROOT/"versions/v0.6.1/go2_service.py"))
turn = Command("turn_relative",8,"test")


class LiveTurnTests(unittest.TestCase):
    def test_closed_scope(self):
        self.assertEqual(action_for(None),"probe")
        self.assertEqual(action_for(turn),"left8")
        self.assertEqual(action_for(Command("turn_relative",15,"test")),"left15")
        with self.assertRaises(ValueError):
            action_for(Command("turn_relative",16,"test"))
        for cmd in [Command("turn_relative",9,"test"),Command("move_forward",.01,"test"),
                    Command("turn_relative",float("nan"),"test")]:
            with self.assertRaises(ValueError):
                action_for(cmd)

    def test_interlock(self):
        state=dict(publishers=["s2_router","closed_loop_controller"],bridge=True,error_code=100,
                   samples=50,violations=[],
                   remote_idle=True,height=.32,soc=67)
        agent["check"](state)
        for key,value in [("remote_idle",False),("error_code",1002),("height",.10),
                          ("samples",1),("violations",["remote_override"]),("error_code",0),
                          ("error_code",1000),("error_code",1001),("error_code",1013),
                          ("publishers",["unknown"]),("bridge",False)]:
            with self.assertRaises(RuntimeError):
                agent["check"](dict(state,**{key:value}))
        head=b"\x55\x51\0\0"
        self.assertTrue(agent["neutral"](head+bytes(20)))
        self.assertFalse(agent["neutral"](head+struct.pack("<5f",.2,0,0,0,0)))

    def test_stop_keeps_feedback_alive(self):
        times=[]
        ticks=[0.]
        hold=agent["hold_zero"]
        from unittest.mock import patch
        with patch.dict(hold.__globals__,now=lambda:ticks[0]):
            hold(lambda:times.append(ticks[0]),lambda:ticks.__setitem__(0,ticks[0]+.005))
        self.assertEqual(len(times),10)
        self.assertGreaterEqual(ticks[0],.3)
        self.assertLess(max(b-a for a,b in zip(times,times[1:])),.04)

    def test_wrap(self):
        a=dict(x=0,y=0,yaw=178)
        self.assertEqual(agent["relative"](a,dict(a,yaw=-174))["turn"],8)

    def test_decision_baseline(self):
        p=dict(x=0,y=0,yaw=179.5)
        expected=dict(stamp=10,pose=p)
        agent["check_baseline"](expected,dict(p,yaw=-179.5),20)
        for pose,stamp in [(p,60),(p,9),(dict(p,x=.1),11),(dict(p,yaw=176),12)]:
            with self.assertRaises(RuntimeError):
                agent["check_baseline"](expected,pose,stamp)

    def simulate(self, fault=None):
        calls=[]
        def fake(device, command, emit):
            emit("service.ready",{})
            def frame(i):
                emit("evidence.received",dict(frame_id=i,pose=dict(x=0,y=0,yaw=(i-1)*8),
                     camera_stamp=1 if fault=="stale" else i,
                     jpeg=base64.b64encode(b"\xff\xd8test"+bytes([i])).decode()))
            frame(1)
            for kind in ("motion.reserve","motion.started","motion.zero","motion.settled"):
                if fault==kind:
                    continue
                emit(kind,{})
            if fault=="lost":
                raise TimeoutError()
            frame(2)
            emit("service.finished",dict(delta=dict(forward=0,left=0,turn=8)))
        def reply(body,timeout):
            calls.append(body)
            self.assertNotIn("tools",body)
            return dict(choices=[dict(finish_reason="stop",message=dict(role="assistant",
                content=json.dumps(dict(verdict="符合",reason="mock"))))])
        with TemporaryDirectory() as root:
            ok=trial(None,turn,Qwen("mock",1,reply),Path(root),lambda r:None,fake)
            log=(Path(root)/"events.jsonl").read_text(encoding="utf8")
            self.assertNotIn("base64",log)
            self.assertEqual(ok,not fault)
            self.assertEqual(len(calls),int(not fault))
            self.assertIn("task.failed" if fault else "task.completed",log)
            self.assertTrue((Path(root)/"index.html").exists())

    def test_ordered_turn(self):
        self.simulate()

    def test_no_premature_acceptance(self):
        for fault in ["motion.settled","motion.zero","lost","stale"]:
            with self.subTest(fault=fault):
                self.simulate(fault)

