import io
import json
import os
import unittest
from unittest.mock import patch

from nav_planner.demo import scripted
from nav_planner.qwen import Call, ModelError, Qwen
from nav_planner.session import Session
from nav_planner.tools import Tools, TOOLS
from nav_replay.events import Recording


def answer(*calls, text=""):
    return dict(choices=[dict(finish_reason="tool_calls" if calls else "stop",
                              message=dict(role="assistant", content=text,
                                           tool_calls=[c.wire() for c in calls]))])


def session(transport, tools=None, limit=8):
    return Session(Qwen("test", 10, transport), tools or Tools(), io.StringIO(), limit)


def script(*items):
    replies = iter(items)
    return lambda body, timeout: next(replies)


class PlannerTests(unittest.TestCase):
    def test_tool_protocol_and_archive(self):
        archive = Recording("history")
        for i in range(1, 4):
            archive.images[i] = f"data:image/jpeg;base64,photo{i}"
            archive.emit("go2", "evidence.received",
                         dict(frame_id=i, camera_stamp=i, pose=dict(x=i, y=0, yaw=0),
                              segment=1, epoch=0, reason="estimated", gap_ms=12, reference=["odom","base"]))
        demo = scripted(True)
        requests = []

        def transport(body, timeout):
            requests.append(json.loads(json.dumps(body)))
            return demo(body, timeout)

        s = session(transport, Tools(archive, 2))
        self.assertTrue(s.execute("test", "demo"))
        self.assertEqual(len(requests), 6)
        self.assertEqual(requests[0]["tools"], TOOLS)
        messages = requests[1]["messages"]
        self.assertEqual([m["tool_call_id"] for m in messages if m["role"] == "tool"],
                         [c["id"] for c in messages[2]["tool_calls"]])
        self.assertEqual(messages[-1]["content"][1]["image_url"]["url"], archive.images[2])
        self.assertNotIn("photo3", str(requests))
        self.assertNotIn("base64", s.journal.getvalue())
        events = list(map(json.loads, s.journal.getvalue().splitlines()))
        self.assertEqual(events, s.run.events)
        self.assertEqual({e["mode"] for e in events}, {"simulation"})
        self.assertEqual({e["payload"]["name"] for e in events if e["type"] == "tool.completed"},
                         {t["function"]["name"] for t in TOOLS})
        nav = [e for e in events if e["source"] == "mock_vln"]
        self.assertEqual([e["type"] for e in nav],
                         ["navigation.requested","navigation.started","navigation.cancelled"])
        self.assertEqual(len({e["operation_id"] for e in nav}), 1)
        self.assertTrue(nav[0]["operation_id"])
        self.assertEqual(len(s.tools.notes), 1)
        self.assertIn(s.tools.notes[0], messages_text(requests[-1]))

    def test_reject_invalid_tools(self):
        for name, args in [("shell", "{}"), ("get_history", '{"x":0}'), ("get_latest_frame", "{}"),
                           ("write_log", "bad"), ("write_log", '{"text":42}'),
                           ("write_log", '{"text":"x","text":"y"}'), ("start_vln", '{"instruction":"右转"}')]:
            with self.subTest(name=name, args=args):
                s = session(script(answer(Call("x", name, args)), answer(text="done")))
                self.assertFalse(s.execute("test","demo"))
                self.assertIn("tool.failed", s.journal.getvalue())
                self.assertFalse(s.tools.notes)
                self.assertFalse(s.tools.vln.active)

    def test_duplicate_call_never_repeats_write(self):
        call = Call("write1", "write_log", '{"text":"note"}')
        for replies, expected in [([answer(call, call)], []), ([answer(call), answer(call)], ["note"])]:
            s = session(script(*replies))
            self.assertFalse(s.execute("test","demo"))
            self.assertEqual(s.tools.notes, expected)
            self.assertIn("planner.failed", s.journal.getvalue())

    def test_stale_stop_and_exclusion(self):
        vln = Tools().vln
        emit = lambda *args: None
        old = vln.start("go forward", emit)["operation_id"]
        vln.cancel(old, emit)
        new = vln.start("turn right", emit)["operation_id"]
        with self.assertRaises(ValueError):
            vln.cancel(old, emit)
        with self.assertRaises(ValueError):
            vln.start("turn left", emit)
        self.assertEqual(vln.active, new)

    def test_limit_cancels_simulation(self):
        s = session(script(answer(Call("start","start_vln",'{"instruction":"go forward"}'))), limit=1)
        self.assertFalse(s.execute("test","demo"))
        self.assertIsNone(s.tools.vln.active)
        self.assertIn("navigation.cancelled", s.journal.getvalue())

    def test_timeout_no_retry_or_secret(self):
        def timeout(body, seconds):
            raise TimeoutError("secret-error")
        s = session(timeout)
        self.assertFalse(s.execute("test","demo"))
        self.assertEqual(s.turn, 1)
        self.assertNotIn("secret-error", s.journal.getvalue())

    def test_timeout_while_running_cancels_operation(self):
        def transport(body, seconds):
            if len(body["messages"]) == 2:
                return answer(Call("start", "start_vln", '{"instruction":"turn right"}'))
            raise TimeoutError()
        s = session(transport)
        self.assertFalse(s.execute("test", "demo"))
        self.assertIsNone(s.tools.vln.active)
        self.assertEqual([e["type"] for e in s.run.events[-3:]],
                         ["planner.failed", "navigation.cancelled", "task.state_changed"])

    @patch("nav_planner.__main__.post")
    def test_online_frame_requires_consent(self, post):
        from nav_planner.__main__ import main
        argv = ["nav_planner", "--online", "--goal", "test", "--frame", "123"]
        with patch("sys.argv", argv), patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit) as exc:
            main()
        self.assertEqual(exc.exception.code, 2)
        post.assert_not_called()

    def test_late_reply_is_not_executed(self):
        s = session(script(answer(Call("late","write_log",'{"text":"note"}'))))
        with patch("nav_planner.qwen.time.monotonic", side_effect=[1,12]):
            self.assertFalse(s.execute("test","demo"))
        self.assertEqual(s.tools.notes, [])

    def test_malformed_or_truncated(self):
        for item in [{}, answer(), {"choices":[{"finish_reason":"length","message":{"role":"assistant","content":"oops"}}]}]:
            with self.assertRaises(ModelError):
                Qwen("test",10,script(item)).chat([])
        with self.assertRaises(ModelError):
            Qwen("test",10,script(answer(text="[]"))).chat([],structured=True)

    @patch.dict(os.environ, {"DASHSCOPE_API_KEY":"test-credential"})
    @patch("nav_planner.qwen.http.client.HTTPSConnection")
    def test_http_boundary(self, connection):
        conn = connection.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(answer(text='{"ok":true}')).encode()
        self.assertEqual(Qwen("test", 6).chat([], structured=True).text, '{"ok":true}')
        connection.assert_called_once_with("dashscope.aliyuncs.com", timeout=6)
        method, path, data, headers = conn.request.call_args.args
        self.assertEqual((method,path), ("POST","/compatible-mode/v1/chat/completions"))
        self.assertEqual(json.loads(data)["response_format"]["type"], "json_object")
        self.assertNotIn(b"test-credential", data)
        self.assertEqual(headers["Authorization"], "Bearer test-credential")
        for status in (302,401,429,500):
            response.status = status
            with self.assertRaisesRegex(ModelError, str(status)):
                Qwen("test", 6).chat([])
        self.assertEqual(conn.request.call_count,5)


def messages_text(body):
    return "".join(m["content"] for m in body["messages"] if m["role"] == "tool")
