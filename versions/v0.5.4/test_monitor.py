import ast
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import threading
import requests
from monitor import Store, Handler, ThreadingHTTPServer, ROOT


def sample(n,age=0):
    return dict(samples={"odom":dict(age=age,vx=.1,vy=0,wz=.2)},
                processes={"ros_bridge.py":True},t=n)


class TestTelemetry(TestCase):
    def test_agent_has_no_motion_output(self):
        tree=ast.parse((ROOT/"telemetry_agent.py").read_text(encoding="utf8"))
        methods={n.attr for n in ast.walk(tree) if isinstance(n,ast.Attribute)}
        self.assertIn("create_subscription",methods)
        self.assertFalse(methods & {"publish","create_publisher","create_client","call_async","sendto"})

    def test_stale(self):
        store=Store()
        self.assertFalse(store.snapshot()["online"])
        with patch("monitor.time.monotonic",return_value=3):
            store.update(sample(1))
            self.assertTrue(store.snapshot()["online"])
        with patch("monitor.time.monotonic",return_value=6):
            self.assertFalse(store.snapshot()["online"])
        store.update(sample(2,1.2))
        self.assertIsNone(store.snapshot()["history"][-1][1])
        store.status("断开")
        self.assertFalse(store.snapshot()["online"])

    def test_missing_enable(self):
        store=Store()
        for i in range(180):
            store.update(sample(i))
        self.assertEqual(len(store.snapshot()["history"]),150)
        self.assertNotIn("enable",store.snapshot()["packet"]["samples"])
        self.assertIn("未收到",store.previous["使能消息"])

    def test_readonly(self):
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as http, requests.Session() as s:
            s.trust_env=False
            http.store=Store()
            threading.Thread(target=http.serve_forever,daemon=True).start()
            url=f"http://127.0.0.1:{http.server_port}/api/telemetry"
            try:
                self.assertFalse(s.get(url,timeout=2).json()["online"])
                self.assertEqual(s.post(url,timeout=2).status_code,501)
                self.assertEqual(s.get(url,timeout=2,headers={"Host":"invalid"}).status_code,403)
            finally:
                http.shutdown()
