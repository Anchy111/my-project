import base64
import hashlib
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nav_replay.events import Recording
from nav_replay.report import render
from nav_planner.traj5 import Traj5
from nav_replay.review import restore_shadow
from nav_planner.shadow import Shadow, read_frames
from nav_planner.endpoint import routes

JPEG = b"\xff\xd8input"


class Service:
    frame = None

    def __init__(self, probabilities):
        self.probs = iter(probabilities)
        self.posts = []

    def __call__(self, path, body=None, mime=None):
        if path == "/health":
            return dict(model_loaded=True, config=dict(policy="traj5"))
        if path == "/frame":
            return self.frame
        assert path == "/navigate" and JPEG in body
        self.posts.append(body)
        d = dict(status="ok", waypoints=[[1,0,.1]]*5, stop_prob=next(self.probs), mode=1)
        self.frame = dict(ts=len(self.posts), image_b64=base64.b64encode(JPEG).decode(),
                          decision=d, instruction=routes("single")[0])
        return d


class ShadowTests(unittest.TestCase):
    def setUp(self):
        self.runlog = Recording("demo")
        self.runner = Shadow(self.runlog, StringIO())
        self.rows = [(dict(id=i, pose={}, sha256=hashlib.sha256(JPEG).hexdigest()), JPEG)
                     for i in range(1, 6)]

    def test_history_and_stop(self):
        api = Service([.9,.1,.81,.9])
        self.runner.execute(self.rows, Traj5(api), None)
        self.assertEqual(len(api.posts), 4)
        self.assertIn(b'"reset": true', api.posts[0])
        self.assertTrue(all(b'"reset": false' in b for b in api.posts[1:]))
        self.assertEqual(self.runner.manager.state, "closed")
        self.assertNotIn("task.completed", [e["type"] for e in self.runlog.events])
        self.assertIn("stop_candidate", render({"shadow":self.runlog}))
        self.assertEqual(self.runner.manager.memory.entries[-1]["data"]["reason"],"stop_candidate")

    def test_strict_threshold_and_reset(self):
        api = Service([.79, .81, .8, .8000000000000002, .95])
        client = Traj5(api)
        client.begin(routes("single")[0], expected=None)
        rows = [client.step(JPEG) for _ in range(5)]
        self.assertEqual([r["hits"] for r in rows], [0, 1, 0, 1, 2])
        self.assertEqual([r["stop_candidate"] for r in rows], [False]*4 + [True])

    def test_limit(self):
        self.runner.execute(self.rows[:1], Traj5(Service([.9])), None)
        self.assertEqual(self.runner.manager.memory.entries[-1]["data"]["reason"],"frame_limit")

    def test_interference(self):
        api = Service([.1])
        obj = Traj5(api)
        obj.begin(routes("single")[0], expected=None)
        api.frame = dict(ts=123)
        with self.assertRaises(ValueError):
            obj.step(JPEG)
        self.assertFalse(api.posts)

    def test_no_retry(self):
        for bad in (1.1, -1, None, float("nan")):
            api = Service([bad])
            obj = Traj5(api)
            obj.begin(routes("single")[0], expected=None)
            for _ in range(2):
                with self.assertRaises(ValueError):
                    obj.step(JPEG)
            self.assertEqual(len(api.posts),1)

    def test_bad_input(self):
        api = Service([.1])
        self.rows[0][0]["sha256"] = "bad"
        with self.assertRaises(ValueError):
            self.runner.execute(self.rows, Traj5(api), None)
        self.assertEqual(self.runner.manager.state,"blocked")
        self.assertFalse(api.posts)

    def test_follow_and_restore(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root/"frames.jsonl"
            image = root/"000001.jpg"
            row = dict(self.rows[0][0], image=image.name, camera_stamp=2,
                       pose=dict(x=1,y=2,yaw=3), reason="estimated")
            image.write_bytes(JPEG)
            manifest.write_bytes(b'{"id":')
            def finish(_):
                manifest.write_bytes((json.dumps(row)+"\n").encode())
            with patch("nav_planner.shadow.time.sleep", side_effect=finish) as wait:
                self.runner.execute(read_frames(root,1,True), Traj5(Service([.2])), None)
            wait.assert_called_once()
            journal = root/"demo/events.jsonl"
            journal.parent.mkdir()
            journal.write_text(self.runner.journal.getvalue(),encoding="utf8")
            restored = restore_shadow(journal, root)["shadow"]
            self.assertEqual(restored.images,self.runlog.images)
            image.write_bytes(JPEG+b"changed")
            with self.assertRaises(ValueError):
                restore_shadow(journal, root)

    def test_wrong_cache_response(self):
        api = Service([.1])
        def wrong_frame(*args):
            result = api(*args)
            if args[0] == "/navigate":
                api.frame["instruction"] = "other"
            return result
        with self.assertRaises(ValueError):
            self.runner.execute(self.rows,Traj5(wrong_frame),None)
        self.assertEqual(len(api.posts),1)
        self.assertFalse(any(e["type"]=="shadow.prediction" for e in self.runlog.events))

