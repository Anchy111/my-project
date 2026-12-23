import io
import json
import unittest
import urllib.error
import urllib.request
from PIL import Image
from go2_upload import jpeg, upload
from preview import server


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.s = server(0)
        self.addCleanup(self.s.server_close)
        self.addCleanup(self.s.shutdown)
        self.client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.url = "http://127.0.0.1:%d" % self.s.server_port

    def get(self, path):
        with self.client.open(self.url + path, timeout=2) as r:
            return r.read()

    def test_camera(self):
        self.assertIn(b"/history", self.get("/"))
        self.assertEqual(json.loads(self.get("/history")), [])
        raw = bytes([0, 0, 255]*4+[0,0])*4
        data = jpeg(4, 4, "bgr8", 14, raw)
        self.assertEqual(data, jpeg(4, 4, "rgb8", 12, bytes([255,0,0]*16)))
        for i in range(13):
            upload(self.client, self.s.token, data, self.s.server_port)
        rows = json.loads(self.get("/history"))
        self.assertEqual([x["id"] for x in rows], list(range(13,1,-1)))
        frame = self.get("/image/13.jpg")
        self.assertEqual(frame, data)
        self.assertGreater(Image.open(io.BytesIO(frame)).getpixel((1,1))[0], 240)
        with self.assertRaises(urllib.error.HTTPError):
            self.get("/image/1.jpg")

    def test_invalid(self):
        for token, code in [("bad",403), (self.s.token,400)]:
            with self.assertRaises(urllib.error.HTTPError) as err:
                upload(self.client, token, b"invalid", self.s.server_port)
            self.assertEqual(err.exception.code, code)
        self.assertEqual(json.loads(self.get("/history")), [])
