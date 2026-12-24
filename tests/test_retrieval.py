import base64
import io
import json
import unittest
from copy import deepcopy

from nav_planner.memory_tools import MemoryTools
from nav_planner.qwen import Qwen, Call
from nav_planner.retrieval import RetrievalEndpoint
from nav_planner.task_memory import TaskManager
from nav_replay.sources import ROOT
from test_managed import config, fake
from test_endpoint import fixture


def call(uid, name, **args):
    return Call(uid,name,json.dumps(args))


def tool_reply(*calls):
    return dict(choices=[dict(finish_reason="tool_calls" if calls else "stop",
                              message=dict(role="assistant",content="" if calls else "READY",
                                           tool_calls=[c.wire() for c in calls]))])


def experiment(api):
    cfg = config()
    cfg.update(json.loads((ROOT/"versions/v0.6.1/retrieval.json").read_text(encoding="utf8")))
    cfg["cases"] = cfg["cases"][:1]
    archive = fixture()
    archive.images = {i:"data:image/jpeg;base64,"+base64.b64encode(str(i).encode()).decode() for i in archive.images}
    return RetrievalEndpoint(Qwen("test",10,api),archive,io.StringIO(),cfg)


class RetrievalTests(unittest.TestCase):
    def test_autonomous_exchange(self):
        sent = []
        def transport(body, timeout):
            sent.append(deepcopy(body))
            if "tools" not in body:
                return fake(body,timeout)
            if len(sent)==2:
                return tool_reply(call("a","get_keyframes"),call("b","get_task_memory"))
            if len(sent)==3:
                return tool_reply(call("c","get_frame",frame_id=88),call("d","write_memory",text="seen"),
                                  call("e","get_journey_summary"),call("f","get_navigation_history"))
            return tool_reply()
        s = experiment(transport)
        self.assertEqual(s.play(),["accepted"])
        self.assertEqual(len(sent),5)
        self.assertEqual([m["tool_call_id"] for m in sent[-1]["messages"] if m["role"]=="tool"],list("abcdef"))
        prepared = [e["payload"] for e in s.run.events if e["type"]=="model.prepared"]
        self.assertEqual([p["frames"] for p in prepared],[[],[90],[90],[90,88],[90,88]])
        self.assertTrue(prepared[-1]["retrieved"])
        self.assertNotIn("base64",s.journal.getvalue())
        self.assertEqual([m["data"]["text"] for m in s.manager.memory.entries if m["kind"]=="note"],["seen"])
        self.assertEqual(len([e for e in s.run.events if e["type"]=="tool.completed"]),6)
        self.assertEqual(s.run.images.keys(),{88,90})

    def test_no_forced_tool(self):
        def api(body,timeout):
            return tool_reply() if "tools" in body else fake(body,timeout)
        s = experiment(api)
        self.assertEqual(s.play(),["accepted"])
        self.assertFalse(any(e["type"]=="tool.requested" for e in s.run.events))
        self.assertEqual(list(s.run.images),[90])

    def test_scope_and_limits(self):
        m = TaskManager("a")
        m.frame,m.state = 90,"verifying"
        t = MemoryTools(m,{e["payload"]["frame_id"]:e["payload"] for e in fixture().events})
        save = lambda *args:dict(id="M07")
        t.index(90,save)
        for i in (85,90,91,True,"87","../x"):
            with self.assertRaises(ValueError):
                t.execute(call("bad"+str(i),"get_frame",frame_id=i),save)
        for i in [86,87]:
            self.assertEqual(t.execute(call(str(i),"get_frame",frame_id=i),save)["frame_id"],i)
        for bad in [call("more","get_frame",frame_id=88),call("path","get_frame",frame_id=87,path="/"),
                    call("cmd","start_vln"),call("note","write_memory",text="password=x")]:
            with self.assertRaises(ValueError):
                t.execute(bad,save)
        m.frame = 91
        with self.assertRaises(ValueError):
            t.execute(call("expired","get_task_memory"),save)

    def test_duplicate_never_writes_twice(self):
        def api(body,timeout):
            if "tools" in body:
                return tool_reply(call("same","write_memory",text="one"))
            return fake(body,timeout)
        s = experiment(api)
        self.assertEqual(s.play(),["blocked"])
        self.assertEqual(sum(m["kind"]=="note" for m in s.manager.memory.entries),1)
        self.assertNotIn("task.completed",s.journal.getvalue())

    def test_notes_are_task_local(self):
        def api(body,timeout):
            if "tools" not in body:
                return fake(body,timeout)
            messages = body["messages"]
            if len(messages)==2:
                return tool_reply(call("notes","get_task_memory"),call("add","write_memory",text="test note"))
            read = next(m for m in messages if m.get("tool_call_id")=="notes")
            self.assertEqual([m["kind"] for m in json.loads(read["content"])["records"]],["goal"])
            return tool_reply()
        s = experiment(api)
        s.cfg["cases"].append(dict(label="separate",target="single",frames=[91,94]))
        self.assertEqual(s.play(),["accepted","accepted"])

    def test_no_unrequested_photos_and_failure_is_visible(self):
        def api(body,timeout):
            if "tools" not in body:
                return fake(body,timeout)
            if len(body["messages"])==2:
                return tool_reply(call("forbidden","get_frame",frame_id=91))
            return tool_reply()
        s = experiment(api)
        s.play()
        self.assertIn("tool.failed",s.journal.getvalue())
        self.assertEqual(list(s.run.images),[90])

    def test_final_verification_mandatory_after_three_tool_turns(self):
        def api(body,timeout):
            if "tools" in body:
                return tool_reply(call("id"+str(len(body["messages"])),"get_keyframes"))
            return fake(body,timeout)
        s = experiment(api)
        self.assertEqual(s.play(),["accepted"])
        self.assertEqual(sum(e["type"]=="retrieval.completed" for e in s.run.events),3)
        self.assertEqual(sum(e["type"]=="verifier.completed" for e in s.run.events),1)
