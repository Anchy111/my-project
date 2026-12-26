import io
import hashlib
import json
import unittest

from nav_planner.loop import Loop, configuration
from nav_planner.qwen import Qwen
from nav_planner.traj5 import Traj5
from nav_replay.report import render
from nav_replay.review import restore_loop
from unittest.mock import Mock
from test_endpoint import fixture
from test_managed import fake
from test_retrieval import tool_reply
from test_shadow import Service, JPEG
from test_visual_endpoint import answer


class DynamicService(Service):
    def __call__(self, path, body=None, mime=None):
        data = super().__call__(path,body,mime)
        if path=="/navigate":
            self.frame["instruction"] = json.loads(body.split(b"\r\n\r\n")[1].split(b"\r\n")[0])["instruction"]
        return data


def setup(probabilities, verdict="TOO_FAR"):
    cfg = configuration()
    archive = fixture()
    archive.events = archive.events[:16]
    for n,e in enumerate(archive.events):
        p = e["payload"]
        p.update(folder=cfg["cases"][n//8]["folder"],id=n%8+1,sha256=hashlib.sha256(JPEG).hexdigest())
        archive.images[p["frame_id"]] = "data:image/jpeg;base64,/9hpbnB1dA=="
    def transport(body,timeout):
        if "tools" in body:
            return tool_reply()
        packet = json.loads(body["messages"][1]["content"][0]["text"])
        if "allowed" in packet:
            return fake(body,timeout)
        a = answer(packet["frame_id"],proximity="DISTANT",approach="AISLE",verdict=verdict)
        return dict(choices=[dict(finish_reason="stop",message=dict(role="assistant",content=json.dumps(a)))])
    return Loop(Qwen("fake",10,transport),archive,io.StringIO(),cfg,Traj5(DynamicService(probabilities)),None)


class LoopTests(unittest.TestCase):
    def test_retry_and_isolation(self):
        run = setup([.9]*8)
        self.assertEqual(run.play(),["unresolved","unresolved"])
        def payloads(name):
            return [e["payload"] for e in run.run.events if e["type"]==name]
        sent = payloads("navigation.sent")
        self.assertEqual([p["reset"] for p in sent],[True,False]*4)
        self.assertNotEqual(sent[0]["instruction"],sent[2]["instruction"])
        self.assertEqual([p["marker"] for p in payloads("robot.stopped")],[88,92,96,100])
        self.assertEqual([p["frame_id"] for p in payloads("evidence.received")],[89,93,97,101])
        self.assertEqual(min(run.retriever.available),94)
        self.assertIn("traj5_replay",render({"endpoint":run.run}))
        self.assertNotIn("base64",run.journal.getvalue())

    def test_supplement_no_reset(self):
        run = setup([.9]*4,"NEED_EVIDENCE")
        self.assertEqual(run.play(),["insufficient"]*2)
        self.assertEqual(sum(e["type"]=="navigation.started" for e in run.run.events),2)

    def test_offline_restore(self):
        run = setup([.9]*8)
        run.play()
        log = Mock()
        log.open.return_value = io.StringIO(run.journal.getvalue())
        restored = restore_loop(log,run.archive)["endpoint"]
        self.assertEqual(run.run.events,restored.events)
        self.assertEqual(run.run.images,restored.images)
        run.archive.events[3]["payload"]["sha256"]="changed"
        log.open.return_value = io.StringIO(run.journal.getvalue())
        with self.assertRaises(ValueError):
            restore_loop(log,run.archive)

    def test_no_reuse_on_missing_evidence(self):
        run = setup([.1]*6+[.81,.9]+[.1]*6+[.81,.9])
        self.assertEqual(run.play(),["blocked"]*2)
        self.assertFalse(any(e["type"]=="evidence.received" for e in run.run.events))

    def test_no_stop_no_verification(self):
        run = setup([.1]*16)
        self.assertEqual(run.play(),["blocked"]*2)
        self.assertFalse(any(e["type"]=="verifier.requested" for e in run.run.events))

    def test_conflicting_cache(self):
        run = setup([.9]*8)
        run.expected = 3
        self.assertEqual(run.play(),["blocked"]*2)
        self.assertFalse(any(e["type"]=="navigation.sent" for e in run.run.events))

