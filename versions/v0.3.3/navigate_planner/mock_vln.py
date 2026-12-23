"""Loopback fixture for traj5's latest-frame API. No model or hardware."""

import base64
import io
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer

from PIL import Image, ImageDraw, ImageFont


def sample(index, timestamp):
    sign = (300, 301, 302, 303, 302)[index]
    image = Image.new("RGB", (640, 480), "#dee4e6")
    draw = ImageDraw.Draw(image)
    draw.rectangle((135, 35, 505, 479), fill="#485964")
    draw.rectangle((148, 47, 492, 479), fill="#997054")
    draw.rounded_rectangle((204, 127, 436, 239), 9, fill="#122b40")
    draw.ellipse((436, 287, 462, 313), fill="#e8cf97")
    try:
        font = ImageFont.truetype("arial.ttf", 78)
    except OSError:
        font = ImageFont.load_default(size=78)
    draw.text((320, 182), str(sign), fill="white", anchor="mm", font=font)
    draw.text((12, 10), "SIMULATION / TRAJ5", fill="#122b40")
    stream = io.BytesIO()
    image.save(stream, format="JPEG", quality=90)
    angle = (0, 0.1, 0, 0.3, 0)[index]
    points = [[k / 4, round(k * angle / 2, 3), angle] for k in range(1, 6)]
    return {
        "image_b64": base64.b64encode(stream.getvalue()).decode("ascii"),
        "ts": timestamp,
        "instruction": "Go to room 302." if index < 4 else "Return to room 302.",
        "decision": {
            "type": "waypoints", "trajectory": [p[:2] for p in points],
            "waypoints": points, "stop_prob": (0.05, 0.1, 0.2, 0.85, 0.97)[index],
            "rem_est": (4.5, 3, 1.2, 0.4, 0.1)[index], "mode": int(index == 3),
        },
    }


def demo_frames():
    # The first request sees an empty cache. Each decision is then polled twice.
    frames = [(503, {"error": "no frame yet"})]
    start = time.time() - 5
    for i in range(5):
        frames.extend([(200, sample(i, start + i))] * 2)
    return frames


@contextmanager
def mock_server(frames=None):
    frames = demo_frames() if frames is None else frames
    requests_seen = []
    config = {"policy": "traj5", "device": "mock", "resize": [640, 480]}

    class Handler(BaseHTTPRequestHandler):
        cursor = 0

        def log_message(self, *args):
            pass

        def do_GET(self):
            requests_seen.append(self.path)
            code = 200
            if self.path == "/health":
                body = {"status": "ok", "model_loaded": True, "config": config}
            elif self.path == "/config":
                body = {"status": "ok", "config": config}
            elif self.path == "/frame":
                code, body = frames[min(Handler.cursor, len(frames) - 1)]
                Handler.cursor += 1
            else:
                code, body = 404, {"error": "not found"}
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", requests_seen
        finally:
            server.shutdown()
            worker.join()
