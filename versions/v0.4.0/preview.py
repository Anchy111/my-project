"""Local preview and single SSH connection for installation and reverse forwarding."""
import argparse
import base64
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import secrets
import subprocess
import threading
import time
import webbrowser

from PIL import Image

ROOT = Path(__file__).resolve().parent


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(6)

    def log_message(self, *args):
        pass

    def reply(self, mime, data):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        s = self.server
        if self.headers.get("Host") != "127.0.0.1:%d" % s.server_port:
            return self.send_error(403)
        if self.path == "/":
            return self.reply("text/html; charset=utf-8", (ROOT / "viewer.html").read_bytes())
        with s.lock:
            frames = list(s.frames)
        if self.path == "/history":
            return self.reply("application/json", json.dumps(
                [{"id": i, "time": t, "size": size} for i,t,size,_ in frames]).encode())
        for i, _, _, data in frames:
            if self.path == "/image/%d.jpg" % i:
                return self.reply("image/jpeg", data)
        self.send_error(404)

    def do_POST(self):
        s = self.server
        if self.path != "/frame" or not secrets.compare_digest(
                self.headers.get("Authorization", "").encode(), ("Bearer " + s.token).encode()):
            return self.send_error(403)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 2000000:
                return self.send_error(413)
            data = self.rfile.read(n)
            if len(data) != n:
                raise ValueError()
            with Image.open(io.BytesIO(data), formats=["JPEG"]) as im:
                if im.width * im.height > 4000000:
                    raise ValueError()
                im.load()
                size = im.size
        except (ValueError, OSError, Image.DecompressionBombError):
            return self.send_error(400)
        with s.lock:
            s.count += 1
            s.frames.appendleft((s.count, time.time(), size, data))
        self.send_response(204)
        self.end_headers()


def server(port=5804):
    s = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    s.token, s.lock, s.frames, s.count = secrets.token_hex(24), threading.Lock(), deque(maxlen=12), 0
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def launch(s, direct):
    # Only fixed shell text and base64 Python source go into the remote command.
    code = base64.b64encode((ROOT / "go2_upload.py").read_bytes()).decode()
    env = "" if direct else (
        "source ~/wxj/dog_env.sh </dev/null || exit 1; "
        "export CYCLONEDDS_URI=file://$HOME/wxj/go2lidar_planner/cyclonedds_eth0.xml; ")
    remote = ("umask 077; mkdir -p ~/navigate_planner/v0.4.0 || exit 1; "
              "cd ~/navigate_planner/v0.4.0 || exit 1; "
              "file=$(mktemp ./upload.XXXXXXXX) || exit 1; "
              "echo " + code + " | base64 -d > \"$file\" && "
              "mv \"$file\" go2_upload.py || exit 1; " + env +
              "py=~/xfy/InternNav/internnav-env/bin/python; "
              "test -x \"$py\" || py=python3; "
              "exec \"$py\" -u ~/navigate_planner/v0.4.0/go2_upload.py" + (" --direct" if direct else ""))
    cmd = ["ssh", "-T", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=10",
           "-R", "127.0.0.1:5804:127.0.0.1:5804", "unitree@192.168.1.75",
           "bash -c '" + remote + "'"]
    return subprocess.run(cmd, input=(s.token + "\n").encode()).returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--direct", action="store_true", help="Open idle RealSense directly")
    args = parser.parse_args()
    with server() as s:
        try:
            url = "http://127.0.0.1:5804/"
            print(url, flush=True)
            webbrowser.open(url)
            raise SystemExit(launch(s, args.direct))
        except KeyboardInterrupt:
            pass
        finally:
            s.shutdown()
