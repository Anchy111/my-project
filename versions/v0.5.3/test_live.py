from unittest import TestCase
from unittest.mock import patch
from datetime import datetime
import threading
import hashlib
import live


class MockJournal:
    run_id="test"
    def __init__(self):
        self.log=[]
    def append(self,source,kind,message,**kw):
        self.log.append((kind,kw))
        return {"payload":{"frame_id":kw["index"]}}


class Tests(TestCase):
    def test_slow(self):
        stream=live.archive()
        j=MockJournal()
        s=live.Supervisor(j,next(stream))
        started=threading.Event()
        release=threading.Event()
        calls=[]
        def slow(j,emit,ask,meta,history,memory,stage,keys):
            calls.append((len(history),stage,len(memory)))
            started.set()
            release.wait(5)
            memory.append({"frame":len(history)})
            return "SUPPORTED"
        with patch.object(live,"review",slow):
            s.worker.start()
            try:
                for row,raw in stream:
                    s.publish(row,raw,live.time.monotonic(),0)
                    if row["frame_id"]==13:
                        self.assertTrue(started.wait(2))
                self.assertEqual([len(item[1]) for item in s.queue],[22,41])
            finally:
                with s.cv:
                    s.closed=True
                    s.cv.notify()
                release.set()
                s.worker.join(5)
        self.assertEqual(calls,[(13,"途中",0),(22,"验收",0),(41,"延伸",1)])
        self.assertEqual(s.verdict,"SUPPORTED")
        self.assertEqual([v["index"] for k,v in j.log if k=="review.superseded"],[19,28,36])

    def test_archive(self):
        stream=live.archive()
        next(stream)
        a=list(stream)
        self.assertEqual([r['frame_id'] for r,_ in a],list(range(1,42)))
        t=[datetime.fromisoformat(r["received_at"]) for r,_ in a]
        self.assertTrue(all(x<y for x,y in zip(t,t[1:])))

    def test_recorded(self):
        path=live.RUNS/"20261223-183424-0947fc.db"
        if not path.exists():
            self.skipTest("本地实测记录未随代码发布")
        j=live.Journal(path)
        events=j.events(0,200)
        latest=0
        for e in events:
            p=e["payload"]
            if e["type"]=="navigation.progress":
                latest+=1
                self.assertEqual(hashlib.sha256(j.frame(latest)[1]).hexdigest(),p["sha256"])
            self.assertEqual(latest,p["latest"])
            for i in p.get("frames",[]):
                self.assertTrue(0<i<=p["index"])
            for r in p.get("result",{}).get("recent",[]):
                self.assertLessEqual(r["id"],p["index"])
        self.assertEqual(latest,41)
        self.assertEqual(events[-1]["payload"]["failures"],0)
        self.assertEqual(events[-1]["payload"]["first_stop"],22)
        self.assertIsNone(events[-1]["payload"]["task_success"])
