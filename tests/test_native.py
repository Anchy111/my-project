import io
import runpy
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from nav_planner import native, qwen


class FakeProcess:
    def __init__(self, rows, status=0):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("".join(json.dumps(row) + "\n" for row in rows))
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stdout.close()

    def wait(self):
        return self.status

    poll = wait


def row(index, hits):
    intent = (dict(topic="/polar_stop", data=True) if hits == 2 else
              dict(topic="/polar_goal", world=[1, 4, math.pi/2], slots=[5, 4, 3, 2]))
    return dict(index=index, motion_sent=False, intent=intent,
                prediction=dict(reset=index == 1, hits=hits, stop_prob=0.9 if hits else 0.1))


class NativeTests(unittest.TestCase):
    def test_command_separates_instruction(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "device"
            path.write_text('{"ssh":"robot@example.local"}')
            cmd = native.command(path)
            self.assertNotIn("--enable_motion", " ".join(cmd))
            self.assertNotIn("/cmd_vel_bridge", " ".join(cmd))
            path.write_text('{"ssh":"-oProxyCommand=bad"}')
            with self.assertRaises(ValueError):
                native.command(path)

    def test_request_requires_explicit_online_options(self):
        args = SimpleNamespace(instruction=None, exclusive=False, allow_upload=False,
                               frames=2, expected_ts=None)
        self.assertFalse(native.request_for(args)["online"])
        args.instruction = "turn left and find the door"
        for key, value in (("exclusive", True), ("allow_upload", True), ("expected_ts", "empty")):
            with self.assertRaises(ValueError):
                native.request_for(args)
            setattr(args, key, value)
        self.assertEqual(native.request_for(args)["instruction"], args.instruction)
        args.expected_ts = "nan"
        with self.assertRaises(ValueError):
            native.request_for(args)

    def replay(self, rows, status=0):
        return native.preview([], dict(online=True, frames=3), lambda *_: None,
                              launch=lambda *a, **k: FakeProcess(rows, status))

    def test_lifecycle(self):
        self.assertEqual(self.replay([row(1, 1), row(2, 2)]), "stop_candidate")
        self.assertEqual(self.replay([row(1, 0), row(2, 1), row(3, 0)]), "preview_limit")
        with self.assertRaises(RuntimeError):
            self.replay([row(1, 0)])
        with self.assertRaises(RuntimeError):
            self.replay([row(1, 1), row(2, 2)], 1)

    def test_refuse_stale_or_inconsistent_events(self):
        for rows in ([row(2, 0)], [row(1, 1), row(2, 2), row(3, 0)],
                     [dict(row(1, 0), motion_sent=True)], [row(1, 2)],
                     [dict(row(1, 1), intent={"topic": "/polar_stop", "data": True})]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.replay(rows)

    def test_native_inclusive_comparator_matches_strict_threshold(self):
        worker = runpy.run_path(str(native.ROOT / "versions/v0.6.1/native_preview.py"))
        preview = worker["Preview"](None, native.STOP_THRESHOLD)
        self.assertFalse(.8 >= preview.args.stop_tau)
        self.assertTrue(math.nextafter(.8, 1.) >= preview.args.stop_tau)
        sample = row(2, 0)
        sample["prediction"]["stop_prob"] = .8
        self.assertEqual(native.validate(sample, 2, 1, True), 0)

    def test_fixture_regression(self):
        self.assertEqual(native.validate(row(1, 0), 1, 0, False), 0)
        bad = row(1, 0)
        bad["intent"]["world"][0] = 3
        with self.assertRaises(ValueError):
            native.validate(bad, 1, 0, False)


class KeyTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_key_precedence_and_redaction(self):
        with TemporaryDirectory() as d, patch.object(qwen, "KEY_FILE", Path(d)/".env"):
            with self.assertRaises(qwen.ModelError):
                qwen.api_key()
            qwen.KEY_FILE.write_text("DASHSCOPE_API_KEY=bad value")
            with self.assertRaises(qwen.ModelError) as error:
                qwen.api_key()
            self.assertNotIn("bad value", str(error.exception))
            qwen.KEY_FILE.write_text("# note\nDASHSCOPE_API_KEY='local-value'\n")
            self.assertEqual(qwen.api_key(), "local-value")
            os.environ["DASHSCOPE_API_KEY"] = "from-env"
            self.assertEqual(qwen.api_key(), "from-env")
