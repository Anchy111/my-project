"""Loopback-only preview. Only the currently published report is accessible."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import base64
import json
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            return self.send_error(403)
        mime = "text/html; charset=utf-8"
        if self.path == "/":
            page = self.server.page
        elif hasattr(self.server, "stream") and self.path == "/events":
            page = self.server.stream
            mime = "application/json"
        elif hasattr(self.server, "photos") and self.path.startswith("/photo/") and self.path[7:] in self.server.photos:
            page = self.server.photos[self.path[7:]]
            mime = "image/jpeg"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(page)))
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(page)


class PreviewServer(ThreadingHTTPServer):
    # On Windows address reuse can send users to an older report on the same port.
    allow_reuse_address = False


def start(port):
    server = PreviewServer(("127.0.0.1", port), Handler)
    server.page = b'<meta http-equiv="refresh" content="2">Waiting for first event...'
    Thread(target=server.serve_forever, daemon=True).start()
    print(f"http://127.0.0.1:{server.server_port}/", flush=True)
    return server


def stream_publisher(server, template="stream.html"):
    server.photos = {}
    server.stream = b"[]"
    server.page = Path(__file__).with_name(template).read_bytes()

    def publish(run):
        event = run.events[-1]
        if event["type"] in ("evidence.received", "shadow.input", "navigation.input", "navigation.marker", "direction.input","adjust.input","camera.received"):
            p = event["payload"]
            for frame in p.get("frames") or [p["frame_id"]]:
                server.photos[str(frame)] = base64.b64decode(run.images[frame].split(",")[1])
        if event["type"] == "tool.completed" and event["payload"]["name"] == "get_frame":
            frame = event["payload"]["result"]["frame_id"]
            server.photos[str(frame)] = base64.b64decode(run.images[frame].split(",")[1])
        server.stream = json.dumps(run.events, ensure_ascii=False).encode()
    return publish
