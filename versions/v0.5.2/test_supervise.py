import unittest
from supervise import Trigger,tool,validate,archive,Journal,RUNS
from pathlib import Path
import hashlib


class Tests(unittest.TestCase):
    def test_no_future(self):
        for ids in ([3],[1,1],[0],[True],[1,2,3,4]):
            with self.assertRaises(ValueError):
                tool("get_frames",{"ids":ids},[1,2],[])

    def test_refs(self):
        with self.assertRaises(ValueError):
            validate(dict(verdict="SUPPORTED",memory="OK",observation="OK",evidence_frames=[10]),["SUPPORTED"],[9])

    def test_sequence(self):
        stream=archive()
        next(stream)
        gate=Trigger()
        checks=[]
        for row,raw in stream:
            i=row["frame_id"]
            kind,keys,_=gate.feed(i,raw,row["raw"]["stop_prob"],i==41)
            if kind:
                checks.append((kind,i))
        self.assertEqual(checks,[("途中",13),("途中",19),("验收",22),("延伸",28),("延伸",36),("延伸",41)])
        self.assertEqual(gate.stop,22)

    def test_run(self):
        path=RUNS/"20261223-182303-3517e1.db"
        if not path.exists():
            self.skipTest("本机实测数据库未随代码发布")
        j=Journal(path)
        events=j.events(0,200)
        links={}
        count=0
        for e in events:
            p=e["payload"]
            if e["type"]=="navigation.progress":
                count+=1
                self.assertEqual(count,p["frame_id"])
                self.assertEqual(hashlib.sha256(j.frame(count)[1]).hexdigest(),p["sha256"])
            if e["type"]=="tool.requested":
                links[e["tool_call_id"]]=e["correlation_id"]
            if e["type"]=="tool.completed":
                self.assertEqual(links.pop(e["tool_call_id"]),e["correlation_id"])
                for item in p["result"].get("recent",[]):
                    self.assertLessEqual(item["id"],count)
            for i in p.get("frames",[]):
                self.assertTrue(0<i<=count)
        self.assertFalse(links)
        self.assertEqual(count,41)
        self.assertEqual(events[-1]["payload"]["first_stop"],22)
        self.assertIsNone(events[-1]["payload"]["task_success"])
