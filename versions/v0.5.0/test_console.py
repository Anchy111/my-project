from pathlib import Path
import shutil
import threading
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
import requests

from journal import Journal, RUNS
from server import serve, sample
from vln import record, watch
from dog_agent import line_event
from dog_logs import accept
from send_frames import run


class TestConsole(unittest.TestCase):
    def setUp(self):
        root=RUNS/("test-"+uuid4().hex)
        self.j=Journal.create("simulation",root)
        self.addCleanup(shutil.rmtree,root)

    def test_order(self):
        for n in [2,2,1,3]:
            record(self.j,sample(1,n),42)
        self.assertEqual([r["payload"]["frame_ts"] for r in self.j.events(0,10)],[2,3])
        self.assertEqual(self.j.events(1,2)[0]["sequence"],2)

    def test_log(self):
        self.assertIsNone(line_event("planner.log","frames=33"))
        accept(self.j,line_event("motion.log","[ERROR] password=secretKey"))
        accept(self.j,line_event("observer.log","ODOM_QUIET 234.5"))
        a,b=self.j.events(0,2)
        self.assertNotIn("secretKey",str(a))
        self.assertEqual((a["payload"]["level"],b["payload"]["level"]),("error","info"))
        accept(self.j,line_event("planner.log","[WARN] incompatible QoS"))
        self.assertEqual(self.j.events(2,1)[0]["payload"]["level"],"warn")

    def test_read_only(self):
        record(self.j,sample(1,100),10)
        with serve(self.j,0) as http,requests.Session() as c:
            c.trust_env=False
            threading.Thread(target=http.serve_forever,daemon=True).start()
            base=f"http://127.0.0.1:{http.server_port}/api/v1/runs/{self.j.run_id}"
            try:
                self.assertEqual(c.get(base+"/events?after=-1").status_code,400)
                self.assertEqual(c.get(base+"/events?after=0").json()["next_sequence"],1)
                self.assertEqual(c.get(base+"/frames/1").headers["Content-Type"],"image/jpeg")
                self.assertEqual(c.get(base+"/frames/2").status_code,404)
                self.assertEqual(c.post(base+"/navigate").status_code,501)
            finally:
                http.shutdown()

    @patch("send_frames.get")
    def test_busy(self,get):
        get.side_effect=[{"model_loaded":True},{"config":{"policy":"traj5"}},{"ts":99}]
        c=Mock()
        with self.assertRaises(ValueError):
            run(self.j,c,iter([b"frame"]),"Stop.")
        c.post.assert_not_called()
        self.assertEqual(self.j.events(0,10)[-1]["type"],"inference.failed")

    @patch("send_frames.get")
    def test_timeout(self,get):
        get.side_effect=[{"model_loaded":True},{"config":{"policy":"traj5"}},None]
        c=Mock()
        c.post.side_effect=requests.Timeout
        with self.assertRaises(requests.Timeout):
            run(self.j,c,iter([b"frame"]),"Stop.")
        self.assertEqual(c.post.call_count,1)
        self.assertEqual(self.j.events(0,10)[-1]["type"],"inference.failed")
