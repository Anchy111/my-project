import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from nav_replay.events import Recording
from nav_replay.report import render
from nav_replay.review import restore
from nav_replay.preview import PreviewServer, Handler


def example(uid, cursor):
    run = Recording("planner-" + uid)
    run.emit("pc", "task.started", dict(cursor=cursor, goal="</script><b>test</b>"), mode="simulation")
    run.emit("pc", "task.state_changed", dict(status="dialog_finished"), mode="simulation")
    return run


def replay(events):
    journal = io.StringIO("\n".join(map(json.dumps, events)))
    with patch.object(Path, "open", return_value=journal):
        return restore([Path("events.jsonl")])


class ReviewTests(unittest.TestCase):
    def test_independent_runs_without_js(self):
        runs = replay(example("a", 94).events + example("b", 112).events)
        self.assertEqual(len(runs), 2)
        page = render(runs)
        fallback = page.split('<section id="interactive"')[0]
        self.assertEqual(fallback.count("<details>"), 4)
        self.assertNotIn("</script><b>", page)
        self.assertIn("&lt;b&gt;", fallback)
        self.assertNotIn('<meta http-equiv="refresh"', page)
        self.assertIn('<meta http-equiv="refresh"', render(runs, live=True))

    def test_incomplete_and_foreign_sessions(self):
        run = example("one", 94)
        with self.assertRaises(ValueError):
            replay(run.events[:1])
        run.events[0]["mode"] = "live"
        with self.assertRaises(ValueError):
            replay(run.events)

    def test_wrong_archive(self):
        run = example("one", 94)
        run.emit("pc","tool.completed",dict(name="get_latest_frame",
                 result=dict(frame_id=94, archive="other")),mode="simulation")
        with patch("nav_replay.review.load",return_value=Recording("sync")):
            with self.assertRaisesRegex(ValueError, "来源不符"):
                replay(run.events)

    def test_port_conflict(self):
        with PreviewServer(("127.0.0.1", 0), Handler) as first:
            with self.assertRaises(OSError):
                with PreviewServer(first.server_address, Handler):
                    pass
