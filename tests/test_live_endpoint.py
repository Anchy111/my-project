import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from nav_planner.live_endpoint import LiveEndpoint, select, verdict
from nav_planner.task_memory import TaskManager
from nav_planner.go2_adapter import action_for
from nav_planner.qwen import Call, Reply
from nav_replay.report import render


class Client:
    source = "fake_qwen"

    def __init__(self, kind):
        self.kind = kind
        self.round = 0

    def chat(self, messages, tools, structured, before_send):
        before_send(dict(messages=messages, tools=tools))
        if tools:
            name = self.kind
            args = dict(reason="test")
            if name == "restart_navigation":
                args.update(instruction="approach the brown wooden door and stop before entering it")
            elif name == "turn_relative":
                args.update(angle_deg=-15)
            return Reply("", (Call("id", name, json.dumps(args)),), {})
        self.round += 1
        frame = json.loads(messages[1]["content"][0]["text"])["latest_frame"]
        result = dict(
            frame_id=frame,
            leaves="ONE",
            brown_wood="YES",
            glass_strip="YES",
            paired_handles="NO",
            approach="AISLE",
            identity="MATCH",
            proximity="DISTANT",
            outside=True,
            verdict="TOO_FAR",
            facing="RIGHT" if self.round == 1 else "CENTER",
            reason="test",
        )
        return Reply(json.dumps(result), (), {})


class Nav:
    def begin(self, text, expected):
        self.hits = 0
        return {}

    def step(self, raw):
        self.hits += 1
        return dict(stop_prob=0.81, hits=self.hits, ts=self.hits, stop_candidate=self.hits >= 2)


class LiveTests(unittest.TestCase):
    def test_facing_is_separate_from_proximity(self):
        answer = dict(
            frame_id=4,
            leaves="ONE",
            brown_wood="YES",
            glass_strip="YES",
            paired_handles="NO",
            identity="MATCH",
            outside=True,
            reason="test",
            verdict="ARRIVED",
            approach="THRESHOLD",
            proximity="AT_DOOR",
            facing="RIGHT",
        )
        self.assertEqual(verdict(answer, 4), "MISALIGNED")
        self.assertEqual(verdict(dict(answer, facing="CENTER"), 4), "ARRIVED")
        self.assertEqual(verdict(dict(answer, facing="UNKNOWN"), 4), "NEED_EVIDENCE")
        far = dict(
            answer,
            approach="AISLE",
            proximity="DISTANT",
            verdict="TOO_FAR",
            facing="CENTER",
            alignment="ALIGNED",
        )
        self.assertEqual(verdict(far, 4), "TOO_FAR")
        self.assertEqual(verdict(far, 4, True), "ARRIVED")
        self.assertEqual(verdict(dict(far, facing="LEFT"), 4, True), "NEED_EVIDENCE")
        self.assertEqual(
            verdict(dict(far, facing="LEFT", alignment="MISALIGNED"), 4, True), "MISALIGNED"
        )

    def test_manager_refuses_second_or_unarmed_turn(self):
        for angles in [(), (15,)]:
            m = TaskManager("a", live_angles=angles)
            m.operation = "initial"
            m.operations = {"initial"}
            m.assessments = 1
            m.frame = 4
            m.state = "replanned"

            def request():
                m.apply(
                    "a",
                    "turn.requested",
                    dict(parent_operation="initial", frame_id=4, angle_deg=15),
                    seq=m.last_sequence + 1,
                    source="manager",
                    round_id=2,
                    operation="motion",
                    correlation="c",
                )

            if angles:
                request()
            with self.assertRaises(ValueError):
                request()

    def simulate(self, kind, fault=None):
        ts = 0
        moves = []

        def dispatch(command, emit, baseline):
            nonlocal ts
            ts += 10

            def send(i):
                emit(
                    "evidence.received",
                    dict(
                        frame_id=i,
                        pose=dict(x=0, y=0, yaw=0),
                        reference=["odom", "base_link"],
                        camera_stamp=ts + i,
                        jpeg=base64.b64encode(b"\xff\xd8test" + bytes([ts + i])).decode(),
                    ),
                )

            emit("service.ready", {})
            send(1)
            if command:
                moves.append(action_for(command))
                emit("motion.reserve", {})
                emit("motion.started", dict(target_deg=-15))
                emit("motion.zero", {})
                if fault != "missing":
                    emit("motion.settled", dict(stamp=ts + (3 if fault == "late" else 1.4)))
            send(2)
            emit(
                "service.finished",
                dict(
                    speed=0,
                    yaw_rate=0,
                    remote_idle=True,
                    error_code=100,
                    violations=["remote_override"] if fault == "remote" and ts == 20 else [],
                    delta=dict(turn=-12 if command else 0, forward=0, left=0),
                ),
            )

        with TemporaryDirectory() as path:
            task = LiveEndpoint(
                Path(path), Client(kind), Nav(), None, dispatch, (-15, 15), lambda r: None
            )
            ok = task.play()
            self.assertEqual(ok, not fault, task.run.events[-3:])
            if fault == "remote":
                self.assertEqual(task.manager.assessments, 0)
                self.assertEqual(moves, [])
                self.assertTrue(any(e["type"] == "system.error" and "遥控接管" in e["payload"]["error"]
                                    for e in task.run.events))
                self.assertFalse(any(e["type"] == "verifier.requested" for e in task.run.events))
                return
            self.assertEqual(task.manager.assessments, 1 if fault or kind == "stop_motion" else 2)
            self.assertEqual(moves, ["right15"] if kind == "turn_relative" else [])
            self.assertNotIn("base64", (Path(path) / "events.jsonl").read_text(encoding="utf8"))
            self.assertIn("data:image/jpeg", render({"live_endpoint": task.run}))

    def test_choices(self):
        for kind in ("turn_relative", "restart_navigation", "stop_motion"):
            with self.subTest(kind=kind):
                self.simulate(kind)

    def test_remote_override_during_stop_check(self):
        self.simulate("turn_relative", "remote")

    def test_bad_evidence(self):
        for mode in ("missing", "late"):
            self.simulate("turn_relative", mode)

    def test_no_unapproved_or_multiple_moves(self):
        c = Call("id", "turn_relative", '{"angle_deg":15,"reason":"test"}')
        for calls, allowed in [
            ([c], ()),
            ([c, c], (-15, 15)),
            ([Call("x", "move_forward", '{"distance_m":0.01,"reason":"test"}')], (-15, 15)),
        ]:
            with self.assertRaises(ValueError):
                select(Reply("", calls, {}), "", allowed)
