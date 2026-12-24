import io
import json
import unittest

from nav_planner.managed import ManagedEndpoint
from nav_planner.task_memory import TaskManager
from nav_planner.qwen import Qwen
from nav_replay.sources import ROOT
from test_endpoint import fixture
from test_visual_endpoint import answer


def config():
    base = ROOT / "versions/v0.6.1"
    return {k:v for name in ("visual_endpoint", "memory")
            for k,v in json.loads((base/f"{name}.json").read_text(encoding="utf8")).items()}


def fake(body, timeout):
    packet = json.loads(body["messages"][1]["content"][0]["text"])
    if "allowed" in packet:
        result = dict(instruction=packet["allowed"][0], reason="test")
    else:
        frame = packet["frame_id"]
        changes = {}
        if frame in (116,117):
            changes = dict(identity="UNKNOWN", leaves="UNKNOWN",verdict="NEED_EVIDENCE")
        if frame in (144,148):
            changes = dict(approach="AISLE",proximity="DISTANT",verdict="TOO_FAR")
        result = answer(frame,**changes)
    return dict(choices=[dict(finish_reason="stop",message=dict(role="assistant",content=json.dumps(result)))])


class ManagedTests(unittest.TestCase):
    def test_memory_and_request_equivalence(self):
        import base64
        import hashlib
        sent = []
        def transport(body, timeout):
            sent.append(body)
            return fake(body,timeout)
        archive = fixture()
        archive.images = {i:"data:image/jpeg;base64,"+base64.b64encode(str(i).encode()).decode() for i in archive.images}
        s = ManagedEndpoint(Qwen("test",5,transport),archive,io.StringIO(),config())
        self.assertEqual(s.play(),["accepted","unresolved","unresolved","insufficient"])
        events = s.run.events
        self.assertEqual(events,list(map(json.loads,s.journal.getvalue().splitlines())))
        prepared = [e for e in events if e["type"]=="model.prepared"]
        self.assertEqual(len(prepared),len(sent))
        self.assertEqual(len(prepared),13)
        for e,body in zip(prepared,sent):
            payload = e["payload"]
            content = body["messages"][1]["content"]
            ctx = json.loads(content[0]["text"])
            memory = ctx["task_memory"]["records"]
            saved = {x["payload"]["item"]["id"]:x["payload"]["item"] for x in events[:e["sequence"]]
                     if x["task_id"]==e["task_id"] and x["type"]=="memory.saved"}
            for m in memory:
                self.assertEqual(m["data"],saved[m["id"]]["data"])
            if payload["phase"]=="initial":
                self.assertEqual([m["kind"] for m in memory],["goal"])
            if payload["phase"]=="verifier":
                self.assertIn("stop",[m["kind"] for m in memory])
                self.assertIn("instruction",[m["kind"] for m in memory])
                self.assertEqual(len(content),3)
                uri = content[-1]["image_url"]["url"]
                raw = base64.b64decode(uri.split(",")[1])
                content[-1]["image_url"]["url"] = dict(frame_id=ctx["frame_id"],bytes=len(raw),
                                                       sha256=hashlib.sha256(raw).hexdigest())
            else:
                self.assertEqual(len(content),1)
            self.assertEqual(body,payload["body"])
            self.assertNotIn("base64", str(payload))
        self.assertNotIn("base64",s.journal.getvalue())

    def test_late_operation_and_cross_task(self):
        m = TaskManager("a")
        def apply(kind, op=None, task="a", correlation="request"):
            m.apply(task,kind,{},seq=m.last_sequence+1,source="test",round_id=1,operation=op,correlation=correlation)
        apply("task.started")
        with self.assertRaises(ValueError):
            apply("initial.requested",task="b")
        apply("initial.requested")
        with self.assertRaises(ValueError):
            apply("initial.failed",correlation="stale")
        with self.assertRaises(ValueError):
            apply("initial.completed",correlation="stale")
        apply("initial.completed")
        apply("instruction.validated")
        apply("navigation.requested","first")
        apply("navigation.started","first")
        with self.assertRaises(ValueError):
            apply("navigation.completed","old")
        with self.assertRaises(ValueError):
            apply("evidence.received","first")
        self.assertEqual(m.state,"running")

    def test_memory_is_snapshot_not_mutable_context(self):
        m = TaskManager("one")
        meta = dict(seq=1,source="manager",round_id=0,operation=None,correlation=None)
        m.apply("one","task.started",dict(goal="original"),**meta)
        context = m.context("initial")
        context["records"][0]["data"]["goal"] = "changed"
        self.assertEqual(m.context("initial")["records"][0]["data"]["goal"],"original")
        with self.assertRaises(ValueError):
            m.apply("one","initial.requested",{},**meta)

    def test_timeout_isolated(self):
        def fail(body, timeout):
            raise TimeoutError()
        s = ManagedEndpoint(Qwen("test",5,fail),fixture(),io.StringIO(),config())
        self.assertEqual(s.play(),["blocked"]*4)
        self.assertNotIn("navigation.started",s.journal.getvalue())
        self.assertEqual(len({e["task_id"] for e in s.run.events if e["type"]=="memory.saved"}),4)
