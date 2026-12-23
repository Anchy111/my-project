"""Capture a bounded series over SSH using the Go2 camera subscriber installed by v0.4.0."""
import base64
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
from uuid import uuid4

from PIL import Image

REMOTE = """
import time, base64
from go2_upload import ros_frames, jpeg
frames = ros_frames()
due = 0
count = 0
start = None
try:
    for frame in frames:
        if start is None:
            start = time.monotonic()
        if time.monotonic() - start >= 90:
            break
        if time.monotonic() < due:
            continue
        due = time.monotonic() + 2
        print('JPEG ' + base64.b64encode(jpeg(*frame)).decode(), flush=True)
        count += 1
        if count == 45:
            break
finally:
    frames.close()
"""


def save(folder, index, data):
    received = datetime.now(timezone.utc).isoformat()
    with Image.open(io.BytesIO(data), formats=["JPEG"]) as image:
        image.load()
        size = image.size
    name = f"{index:03}.jpg"
    (folder / name).write_bytes(data)
    row = dict(frame_id=index, image=name, received_at=received, size=size,
               source="/camera/camera/color/image_raw", sha256=hashlib.sha256(data).hexdigest())
    with (folder / "frames.jsonl").open("a", encoding="utf8") as f:
        print(json.dumps(row), file=f)
    print(name, size, received, flush=True)


def gallery(folder):
    rows = [json.loads(line) for line in (folder / "frames.jsonl").read_text().splitlines()]
    cards = []
    for i, row in enumerate(rows, 1):
        name = f"{i:03}.jpg"
        if row["image"] != name or hashlib.sha256((folder/name).read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError(f"第 {i} 帧校验失败")
        stamp = datetime.fromisoformat(row["received_at"]).astimezone().strftime("%H:%M:%S")
        cards.append(f'<a href="{name}"><img src="{name}" alt="{name}">{name}　{stamp}</a>')
    (folder/"index.html").write_text("""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Go2 实拍归档</title>
<style>body{background:#101722;color:white;margin:3%;font:15px system-ui}main{display:grid;
grid-template-columns:repeat(auto-fit,minmax(min(290px,100%),1fr));gap:16px}
a{color:#bcdfef;text-decoration:none}img{width:100%;display:block;border-radius:8px;margin-bottom:5px}</style>
<h2>Go2　/　实拍归档</h2><p>离线照片 · Windows 接收时间 · 点击查看原图</p><main>"""
        + "".join(cards) + "</main>", encoding="utf8")


def main():
    folder = Path(__file__).resolve().parent / "runs" / ("go2-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:5])
    folder.mkdir(parents=True)
    print(folder, flush=True)
    script = base64.b64encode(REMOTE.encode()).decode()
    command = ("source ~/wxj/dog_env.sh >&2 && "
               "export CYCLONEDDS_URI=file://$HOME/wxj/go2lidar_planner/cyclonedds_eth0.xml && "
               "cd ~/navigate_planner/v0.4.0 && echo " + script + " | base64 -d | "
               "timeout 110 ~/xfy/InternNav/internnav-env/bin/python -u -")
    count = 0
    with subprocess.Popen(["ssh", "-T", "-o", "StrictHostKeyChecking=yes",
                           "-o", "NumberOfPasswordPrompts=1", "unitree@192.168.1.75", command],
                          stdout=subprocess.PIPE) as proc:
        try:
            for line in proc.stdout:
                if line.startswith(b"JPEG "):
                    count += 1
                    save(folder, count, base64.b64decode(line[5:].strip(), validate=True))
                if count == 45:
                    break
            if proc.wait(timeout=10) or count < 3:
                raise SystemExit(f"采集未完成，已保留 {count} 张")
        finally:
            if proc.poll() is None:
                proc.terminate()
            if (folder / "frames.jsonl").exists():
                gallery(folder)


if __name__ == "__main__":
    main()
