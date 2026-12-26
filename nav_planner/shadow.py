"""v0.6.1 inference only. Read synchronized RGB + odometry without binding robot controls."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from uuid import uuid4
import webbrowser

from nav_replay.events import Recording
from nav_replay.preview import start, stream_publisher
from nav_replay.report import export
from nav_replay.sources import ROOT
from .endpoint import routes, checked_route
from .qwen import Qwen
from .task_memory import TaskManager
from .traj5 import Traj5, finite, exchange, stamp

CONFIG = ROOT / "versions/v0.6.1"


def read_frames(folder, count, follow=False):
    """Read complete rows only. The producer writes the JPEG before the manifest row."""
    previous = 0
    offset = 0
    manifest = folder / "frames.jsonl"
    for number in range(1, count + 1):
        deadline = time.monotonic() + 20
        while True:
            line = b""
            if manifest.exists():
                with manifest.open("rb") as f:
                    f.seek(offset)
                    line = f.readline()
            if line.endswith(b"\n"):
                break
            if not follow:
                raise ValueError(f"缺少完整的第 {number} 帧")
            if time.monotonic() >= deadline:
                raise TimeoutError("等候采集超时")
            time.sleep(.15)
        offset += len(line)
        row = json.loads(line)
        ts, pose = row["camera_stamp"], row["pose"]
        if (row["id"] != number or row["image"] != f"{number:06}.jpg" or
                not finite(ts) or ts <= previous or row["reason"] != "estimated" or
                not pose or not all(finite(pose[k]) for k in ("x","y","yaw"))):
            raise ValueError(f"第 {number} 帧序号、时间或位姿异常")
        previous = ts
        yield row, (folder / row["image"]).read_bytes()


class Shadow:
    def __init__(self, run, journal, publish=None):
        self.run, self.journal, self.publish = run, journal, publish
        self.manager = TaskManager(run.run_id)
        self.operation = None
        self.correlation = None

    def record(self, source, kind, payload):
        self.run.emit(source, kind, dict(payload, task_state=self.manager.state),
                      mode="shadow", stamp=datetime.now(timezone.utc).isoformat(),
                      task_id=self.run.run_id, round_id=1, operation_id=self.operation,
                      correlation_id=self.correlation)
        print(json.dumps(self.run.events[-1], ensure_ascii=False), file=self.journal, flush=True)
        if self.publish:
            self.publish(self.run)

    def apply(self, source, kind, **payload):
        item = self.manager.apply(self.run.run_id, kind, payload, seq=len(self.run.events)+1,
                                  source=source, operation=self.operation, round_id=1,
                                  correlation=self.correlation)
        self.record(source, kind, payload)
        if item:
            self.record("memory", "memory.saved", dict(item=item))

    def plan(self, client):
        goal = "走到棕色木门前，停在门外，不要进门。"
        self.apply("pc", "task.started", goal=goal, motion_sent=False)
        self.correlation = "plan-1"
        self.apply("pc", "initial.requested", goal=goal, allowed=routes("single"))
        if client:
            prompt = json.loads((CONFIG/"memory.json").read_text(encoding="utf8"))["initial"]
            messages = [dict(role="system", content=prompt),
                        dict(role="user", content=json.dumps(dict(goal=goal, allowed=routes("single")),
                                                            ensure_ascii=False))]
            reply = client.chat(messages, structured=True,
                                before_send=lambda body: self.record("pc", "model.prepared", dict(body=body)))
            result = json.loads(reply.text)
            self.apply(client.source, "initial.completed", result=result, usage=reply.usage)
        else:
            result = dict(instruction=routes("single")[0])
            self.apply("preset", "initial.completed", result=result)
        self.correlation = None
        text = checked_route("single", result["instruction"], None)
        self.apply("manager", "instruction.validated", instruction=text)
        return text

    def execute(self, frames, vln, expected, client=None):
        try:
            text = self.plan(client)
            self.operation = "shadow-1"
            self.apply("manager", "navigation.requested", instruction=text, motion_sent=False)
            cfg = vln.begin(text, expected=expected)
            self.apply("traj5", "navigation.started", instruction=text, config=cfg,
                       status="inference_only")
            count = 0
            reason = "frame_limit"
            for row, jpeg in frames:
                n = row["id"]
                self.run.image(n, jpeg, row["sha256"])
                self.correlation = f"frame-{n}"
                self.record("go2", "shadow.input", dict(frame_id=n, observation=row))
                self.record("pc", "shadow.requested", dict(frame_id=n, reset=count == 0,
                                                          sha256=row["sha256"], instruction=text))
                decision = vln.step(jpeg)
                self.apply("traj5", "shadow.prediction", frame_id=n, pose=row["pose"], **decision)
                count += 1
                if decision["stop_candidate"]:
                    reason = "stop_candidate"
                    break
            if not count:
                raise ValueError("没有可推理的图片")
            self.correlation = None
            self.apply("manager", "shadow.ended", reason=reason, frames=count, motion_sent=False)
        except Exception as exc:
            if self.manager.state != "closed":
                self.apply("manager", "system.error", error=f"{type(exc).__name__} · {exc}")
            raise


def main():
    p = argparse.ArgumentParser(description="独占 traj5 推理，不接运动。默认只显示说明")
    p.add_argument("--check", action="store_true", help="只查模型和缓存时间，不启动推理")
    p.add_argument("--archive", type=Path)
    p.add_argument("--follow", action="store_true", help="等待新建采集目录按序写入")
    p.add_argument("--frames", type=int, default=8)
    p.add_argument("--exclusive", action="store_true", help="确认可独占并重置推理历史")
    p.add_argument("--expected-ts", help="首次使用空缓存填 empty，否则填已核实的时间戳")
    p.add_argument("--online", action="store_true", help="付费千问纯文字规划")
    p.add_argument("--serve", type=int)
    p.add_argument("--open", action="store_true")
    args = p.parse_args()
    if args.check:
        ts = stamp(exchange("/frame"))
        print("model_loaded", exchange("/health")["model_loaded"], "  --expected-ts",
              "'empty'" if ts is None else f"'{ts}'")
        return
    if not args.archive:
        p.print_help()
        return
    if not args.exclusive or not args.expected_ts or not 1 <= args.frames <= 50:
        p.error("请确认独占、缓存时间和帧数 1 到 50")
    expected = None if args.expected_ts == "empty" else float(args.expected_ts)
    api = json.loads((CONFIG/"planner.json").read_text(encoding="utf8"))
    client = Qwen(api["model"], api["timeout"]) if args.online else None
    run = Recording(uuid4().hex[:12])
    out = ROOT/"runs/v0.6.1"/run.run_id
    out.mkdir(parents=True)
    print(out, flush=True)
    server = start(args.serve) if args.serve else None
    publish = stream_publisher(server, "shadow.html") if server else None
    if args.open and server:
        webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
    with (out/"events.jsonl").open("x", encoding="utf8") as journal:
        try:
            Shadow(run, journal, publish).execute(read_frames(args.archive, args.frames, args.follow),
                                                  Traj5(), expected, client)
        finally:
            print(export({"shadow":run}, folder=out), flush=True)
    if server:
        try:
            while True:
                time.sleep(1)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
