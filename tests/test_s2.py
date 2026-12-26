import base64
import json
import sys
from unittest.mock import MagicMock
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from nav_planner.go2_adapter import S2Goal, action_for, session
from nav_planner.live_endpoint import CONFIG
from nav_planner.s2 import S2Endpoint
from nav_planner.qwen import Reply

target = runpy.run_path(str(CONFIG / "go2_service.py"))["s2_target"]


class S2Tests(unittest.TestCase):
    def test_s2_preload_after_serialization(self):
        paramiko = MagicMock()
        client = paramiko.SSHClient.return_value.__enter__.return_value
        cmd = S2Goal(dict(stop_prob=.1,stop_candidate=False,waypoints=[[1,0,0]]*5))
        with TemporaryDirectory() as tmp, patch.dict(sys.modules, {"paramiko":paramiko}), \
                patch("nav_planner.go2_adapter.getpass.getpass",return_value=""), \
                patch("nav_planner.go2_adapter.exchange"):
            device = Path(tmp)/"device"
            device.write_text('{"ssh":"robot@example.local"}')
            with session(device,s2=True) as dispatch:
                dispatch(cmd,None,dict(pose={},camera_stamp=1))
            line = client.exec_command.call_args.args[0]
            self.assertIn("LD_PRELOAD=", line)
            self.assertIn(" s2 ", line)

    def test_targets(self):
        origin = dict(x=1, y=1, yaw=0)
        self.assertEqual(target(dict(topic="/polar_goal", world=[2,1,0]), origin), (2,1,0))
        for intent in [dict(topic="/polar_decision"), dict(topic="/polar_goal",world=[0,1,0]),
                       dict(topic="/polar_goal",world=[2,1.6,0])]:
            with self.assertRaises(RuntimeError):
                target(intent, origin)
        with self.assertRaises(ValueError):
            S2Goal(dict(stop_prob=.81, stop_candidate=False))

    def simulate(self, fault=None):
        t = 0
        commands = []
        class Nav:
            count = 0
            def begin(self,*a,**k):
                return {}
            def step(self,raw):
                self.count += 1
                hits = max(0,self.count-1)
                return dict(ts=10,waypoints=[[1,0,0]]*5,stop_prob=.81 if hits else .8,
                            hits=hits, stop_candidate=hits>=2)

        class Client:
            source = "fake"
            def chat(self,messages,tools,structured,before_send):
                before_send(dict(messages=messages))
                frame = json.loads(messages[1]["content"][0]["text"])["latest_frame"]
                return Reply(json.dumps(dict(frame_id=frame,leaves="ONE",brown_wood="YES",
                    glass_strip="YES",paired_handles="NO",approach="THRESHOLD",identity="MATCH",
                    proximity="AT_DOOR",outside=True,verdict="ARRIVED",facing="CENTER",reason="test")),(),{})

        def dispatch(cmd,emit,baseline):
            nonlocal t
            t+=10
            def photo(i):
                emit("evidence.received",dict(frame_id=i,pose=dict(x=0,y=0,yaw=0),
                    reference=["odom","base_link"],camera_stamp=t+i,
                    jpeg=base64.b64encode(b"\xff\xd8image"+bytes([t+i])).decode()))
            emit("service.ready",{})
            photo(1)
            if cmd:
                commands.append(action_for(cmd))
                emit("s2.selected",dict(world=[1,0,0]))
                emit("motion.reserve",{})
                emit("motion.started",dict(target_world=[1,0,0]))
                emit("s2.accepted",dict(mode="PLANNER"))
                emit("s2.progress",dict(remaining=.3))
                if fault != "no_stop":
                    emit("s2.stopped",dict(mode="STOP"))
                emit("motion.settled",dict(stamp=t+(3 if fault=="late" else 1.5)))
            photo(2)
            emit("service.finished",dict(remote_idle=True,speed=0,yaw_rate=0,error_code=100,
                 violations=[],delta=dict(forward=.7 if cmd else 0,left=0,turn=0)))
        with TemporaryDirectory() as d, patch("nav_planner.s2.exchange",return_value={"ts":10}):
            task=S2Endpoint(Path(d), Client(), Nav(), None, dispatch, (), lambda r:None, cancel=Event())
            ok=task.play()
            self.assertEqual(commands,["s2"],task.run.events[-4:])
            self.assertEqual(ok, fault is None, task.run.events[-4:])
            self.assertEqual(task.manager.assessments,int(fault is None))

    def test_closed_loop(self):
        self.simulate()

    def test_unconfirmed(self):
        self.simulate("no_stop")
        self.simulate("late")
