import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from replay_ui import JsonlReplaySource


class TestSource(unittest.TestCase):
    def test_errors_and_redaction(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            src=JsonlReplaySource(root)
            path=root/"events.jsonl"
            self.assertTrue(src.read(path)["errors"])
            row=dict(kind="start",event_id="e",source="replay",data={"password":"private","thinking":"private"})
            path.write_text(json.dumps(row)+"\nBAD\n"+json.dumps(row),encoding="utf8")
            run=src.read(path)
            self.assertEqual(len(run["errors"]),2)
            self.assertEqual(len(run["events"]),1)
            self.assertNotIn("private",str(run))
            self.assertIsNone(run["events"][0]["occurred_at"])
            with self.assertRaises(ValueError):
                src.read(root.parent/"events.jsonl")

    def test_order(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"events.jsonl"
            path.write_text("\n".join(json.dumps(dict(schema_version=1,event_id=str(i),
                sequence=i,operation_id="nav",type="navigation.progress",payload={})) for i in (2,1)))
            run=JsonlReplaySource(path.parent).read(path)
            self.assertEqual([e["sequence"] for e in run["events"]],[1,2])
            self.assertTrue(run["errors"])
