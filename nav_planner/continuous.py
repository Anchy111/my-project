"""Explicit opt-in continuous Qwen experiment. Simulation only."""
import argparse
import json
from threading import Event
from uuid import uuid4

from nav_replay.preview import start, stream_publisher
from nav_replay.report import export
from nav_replay.sources import ROOT, load
from .qwen import Qwen
from .supervision import Supervisor


def main():
    parser = argparse.ArgumentParser(description="真实千问连续巡检，限模拟 VLN")
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--allow-upload", action="store_true")
    parser.add_argument("--serve", type=int)
    args = parser.parse_args()
    if not (args.online and args.allow_upload):
        parser.error("需 --online --allow-upload，向百炼发送整个 sync 区间及运动摘要并计费")
    base = ROOT / "versions/v0.6.1"
    cfg = json.loads((base/"supervision.json").read_text(encoding="utf-8"))
    api = json.loads((base/"planner.json").read_text(encoding="utf-8"))
    if cfg["batch_size"] != 5 or cfg["max_starts"] != 3 or cfg["max_age_s"] != 6:
        parser.error("该实验使用五帧窗口、三次启动上限与六秒有效期")
    if "棕色木门" not in cfg["goal"] or "不要进门" not in cfg["goal"]:
        parser.error("仅支持棕色木门前停止任务")
    archive = load("sync")
    if len(archive.events) > 65:
        parser.error("最多 65 帧")
    folder = ROOT / "runs/v0.6.1" / uuid4().hex[:12]
    folder.mkdir(parents=True)
    print(folder, flush=True)
    server = start(args.serve) if args.serve is not None else None
    publish = stream_publisher(server) if server else None
    client = Qwen(api["model"], cfg["max_age_s"])
    with (folder/"events.jsonl").open("x", encoding="utf-8") as journal:
        supervisor = Supervisor(client, archive, journal, cfg, publish)
        ok = supervisor.play()
    report = export({"planner · 连续巡检":supervisor.run}, folder=folder)
    print(report, flush=True)
    if server:
        try:
            Event().wait()
        except KeyboardInterrupt:
            server.shutdown()
            server.server_close()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
