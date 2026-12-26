import base64
import json
import runpy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from nav_planner.walk import WalkTask, Walk, leg
from nav_planner.live_endpoint import CONFIG
from nav_planner.qwen import Call, Reply

dog = runpy.run_path(str(CONFIG / "go2_service.py"))


class Models:
    source = "mock_qwen"

    def __init__(self):
        self.checks = 0

    def begin(self, text, expected):
        self.hits = 0
        return {}

    def step(self, raw):
        self.hits += 1
        return dict(
            ts=self.hits,
            stop_prob=0.15,
            hits=0,
            stop_candidate=False,
            waypoints=[[0.4, 0.01, 0]] * 5,
            latency_ms=1,
        )

    def chat(self, messages, tools=None, structured=False, before_send=None):
        before_send(dict(messages=messages, tools=tools))
        if tools:
            args = dict(
                instruction="approach the brown wooden door and stop before entering it", reason="test"
            )
            return Reply("", (Call("t", "restart_navigation", json.dumps(args)),), {})
        packet = json.loads(messages[1]["content"][0]["text"])
        if "lidar" in packet:
            return Reply('{"reason":"blocked"}', (), {})
        self.checks += 1
        near = self.checks == 2
        result = dict(
            frame_id=packet["latest_frame"],
            leaves="ONE",
            brown_wood="YES",
            glass_strip="YES",
            paired_handles="NO",
            identity="MATCH",
            outside=True,
            facing="CENTER",
            reason="test",
            approach="THRESHOLD" if near else "AISLE",
            proximity="AT_DOOR" if near else "DISTANT",
            verdict="ARRIVED" if near else "TOO_FAR",
        )
        return Reply(json.dumps(result), (), {})


class WalkTests(unittest.TestCase):
    def test_no_blind_forward(self):
        for p, pts in [
            (0.81, [[1, 0, 0]]),
            (0.1, [[0, 0, 0.4]]),
            (0.1, [[-0.3, 0, 0]]),
            (0.1, [[0.3, 0.2, 0]]),
        ]:
            with self.assertRaises(ValueError):
                leg(dict(stop_candidate=False, stop_prob=p, waypoints=pts), 0.6)
        with self.assertRaises(ValueError):
            Walk(0.5, 0)

    def test_lidar_and_stale(self):
        scans = [(t, 30, [0.47, 0.44, -0.1]) for t in (0.8, 0.9, 0.99)]
        self.assertFalse(dog["clearance"](scans, 1, 0.3)["clear"])
        with self.assertRaises(RuntimeError):
            dog["clearance"](scans, 2, 0.3)
        self.assertTrue(dog["clearance"]([(t, n, None) for t, n, _ in scans], 1, 0.3)["clear"])

    def test_local_follower(self):
        fn = dog["walk_velocity"]
        p = dict(forward=0, left=0, turn=0)
        self.assertGreater(fn(p, 0.3, 6, 0)[1], 0)
        self.assertIsNone(fn(dict(p, forward=0.26), 0.3, 0, 1))
        for q, t in [(p, 1.5), (dict(p, left=0.09), 0.2), (dict(p, turn=15), 0.1)]:
            with self.assertRaises(RuntimeError):
                fn(q, 0.3, 0, t)

    def scenario(self, mode):
        models = Models()
        cancel = Event()
        moves = []
        t = 0

        def dispatch(cmd, emit, baseline):
            nonlocal t
            t += 10

            def frame(i):
                emit(
                    "evidence.received",
                    dict(
                        frame_id=i,
                        pose=dict(x=0, y=0, yaw=0),
                        reference=["odom", "base_link"],
                        camera_stamp=t + i,
                        jpeg=base64.b64encode(b"\xff\xd8test" + bytes([t + i])).decode(),
                    ),
                )

            emit("service.ready", {})
            emit("lidar.checked", dict(clear=mode != "blocked", nearest_xyz=None))
            frame(1)
            if cmd:
                moves.append(cmd)
                emit("motion.reserve", {})
                emit("motion.started", dict(target_m=cmd.distance, bearing_deg=cmd.bearing))
                if mode == "cancel":
                    cancel.set()
                    raise RuntimeError("cancelled")
                emit("motion.zero", {})
                emit("motion.settled", dict(stamp=t + 1.5 if mode != "stale" else t + 2))
            frame(2)
            emit(
                "service.finished",
                dict(
                    error_code=100,
                    violations=[],
                    speed=0,
                    yaw_rate=0,
                    remote_idle=True,
                    delta=dict(forward=0.28 if cmd else 0, left=0, turn=0),
                ),
            )

        with TemporaryDirectory() as tmp:
            task = WalkTask(
                Path(tmp), models, models, None, dispatch, lambda r: None, cancel, mode != "readonly"
            )
            task.play()
            events = task.run.events
            self.assertEqual(task.manager.state, "closed")
            if mode == "normal":
                self.assertEqual(len(moves), 2, events[-4:])
                self.assertEqual(models.checks, 2)
                self.assertLessEqual(sum(m.distance for m in moves), 0.6)
                self.assertIn("task.completed", [e["type"] for e in events])
            else:
                self.assertEqual(models.checks, 0)
                self.assertEqual(len(moves), int(mode in ("stale", "cancel")))
                if mode == "cancel":
                    self.assertEqual(
                        [e["type"] for e in events if e["type"] != "memory.saved"][-1], "task.cancelled"
                    )

    def test_two_legs_and_review(self):
        self.scenario("normal")

    def test_hold_abort_and_cancel(self):
        for mode in ("blocked", "readonly", "stale", "cancel"):
            with self.subTest(mode=mode):
                self.scenario(mode)
