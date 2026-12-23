import ast
import json
import math
from pathlib import Path
import unittest

from sync_agent import Buffer, relative
from monitor import Store, ROOT


class TestSync(unittest.TestCase):
    def setUp(self):
        self.buf=Buffer()
        for i in range(100):
            t=50+i*.01
            self.buf.add(t,t+2593,dict(x=i,y=0,z=1,yaw=179 if i<50 else -179),["odom","base_link"])

    def test_offset_and_wrap(self):
        r=self.buf.match(2593+50.495)
        self.assertAlmostEqual(r["pose"]["x"],49.5)
        self.assertAlmostEqual(abs(r["pose"]["yaw"]),180)
        self.assertAlmostEqual(r["gap_ms"],10)
        self.assertAlmostEqual(r["nearest_ms"],5)

    def test_body(self):
        d=relative(dict(x=1,y=1,yaw=90),dict(x=0,y=3,yaw=91))
        self.assertAlmostEqual(d["forward"],2)
        self.assertAlmostEqual(d["left"],1)
        self.assertAlmostEqual(d["turn"],1)

    def test_no_extrapolation(self):
        self.assertIsNone(self.buf.match(20)["pose"])
        self.buf.add(51.2,2644.2,dict(x=0,y=0,z=0,yaw=0),["odom","base_link"])
        self.assertEqual(self.buf.match(2644.1)["reason"],"odom_gap")

    def test_clock_jump(self):
        self.buf.add(51,2650,dict(x=0,y=0,z=0,yaw=0),["odom","base_link"])
        self.assertEqual(self.buf.epoch,1)
        self.assertEqual(self.buf.match(2650)["reason"],"warming")

    def test_read_only(self):
        tree=ast.parse((ROOT/"sync_agent.py").read_text(encoding="utf8"))
        names={n.attr for n in ast.walk(tree) if isinstance(n,ast.Attribute)}
        self.assertFalse({"create_publisher","publish","create_client","call_async","sendto"} & names)

    def test_actual_archive(self):
        path=ROOT/"runs/sync-20261223-185159-627c8b"
        if not path.exists():
            self.skipTest("本机归档未发布")
        store=Store(path,True)
        self.assertGreater(len(store.rows),80)
        for r in store.rows:
            if r["pose"]:
                self.assertLessEqual(r["odom_before"],r["odom_target"])
                self.assertLessEqual(r["odom_target"],r["odom_after"])
                self.assertLessEqual(r["gap_ms"],50)
            else:
                self.assertIsNone(r["delta"])
