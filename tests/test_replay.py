import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from nav_replay.events import Recording
from nav_replay.sources import comparison, load, simulation, telemetry


class EventTests(unittest.TestCase):
    def test_demo_without_credentials(self):
        run = load("demo")
        self.assertEqual(run.events[-1]["type"], "robot.stop_unconfirmed")
        self.assertIsNone(run.events[0]["occurred_at"])
        self.assertEqual(run.events[0]["mode"], "simulation")
        self.assertEqual(run.page(0, 1)["next_sequence"], 1)
        self.assertEqual(run.page(2)["events"], [])
        for bad in [-1, 3, True]:
            with self.assertRaises(ValueError):
                run.page(bad)

    def test_unknown(self):
        with self.assertRaises(ValueError):
            load("../.env")

    def test_redaction(self):
        run = Recording("run")
        run.emit("pc", "model.requested", dict(api_key="hidden", prompt="Bearer hidden",
                                               total_tokens=13))
        self.assertNotIn("hidden", str(run.events))
        self.assertEqual(run.events[0]["payload"]["total_tokens"], 13)

    def test_reject_invalid_envelopes(self):
        run = load("demo")
        for field, value in [("schema_version", 2), ("run_id", "another"), ("sequence", 4),
                             ("event_id", "evt-1"), ("occurred_at", "2026-01-01T10:00:00")]:
            event = dict(run.events[0], sequence=3, event_id="evt-3")
            event[field] = value
            with self.assertRaises(ValueError):
                run.append(event)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "events.jsonl"
        raw = b"\xff\xd8fixture"
        (self.path.parent / "000001.jpg").write_bytes(raw)
        self.rows = [
            dict(kind="start", n=0, windows=[[1]]),
            dict(kind="evidence", frames=[1], sha256=[hashlib.sha256(raw).hexdigest()]),
            dict(kind="request", group="A", frames=[1]),
            dict(kind="request", group="B", frames=[1]),
            dict(kind="failure", group="B", error="TimeoutError"),
            dict(kind="response", group="A", result=dict(evidence_frames=[1])),
            dict(kind="compare", complete=False),
            dict(kind="end", n=0, count=1),
        ]

    def read(self):
        records = [json.dumps({"seq": i, "n": 1, "group": None, **r})
                   for i, r in enumerate(self.rows, 1)]
        self.path.write_text("\n".join(records), encoding="utf8")
        return comparison(self.path)

    def test_out_of_order_timeout(self):
        events = self.read().events
        self.assertEqual(events[3]["correlation_id"], events[4]["correlation_id"])
        self.assertEqual(events[-1]["payload"]["failed_requests"], 1)
        self.assertEqual(events[-1]["payload"]["status"], "partial")

    def test_timeout_cannot_become_success(self):
        self.rows[-2]["complete"] = True
        with self.assertRaisesRegex(ValueError, "第 7"):
            self.read()

    def test_broken_hash(self):
        self.rows[1]["sha256"] = ["wrong"]
        with self.assertRaisesRegex(ValueError, "校验失败"):
            self.read()

    def test_foreign_evidence(self):
        self.rows[5]["result"]["evidence_frames"] = [99]
        with self.assertRaisesRegex(ValueError, "第 6"):
            self.read()

    def test_truncated(self):
        self.rows.pop()
        with self.assertRaisesRegex(ValueError, "结束记录"):
            self.read()

    def test_parse_error_location(self):
        self.path.write_text("{", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "第 1"):
            simulation(self.path)

    def test_telemetry_clock(self):
        self.path.write_text('[{"seq":30,"packet":{"samples":{},"t":3}}]', encoding="utf8")
        self.assertIsNone(telemetry(self.path).events[0]["occurred_at"])
