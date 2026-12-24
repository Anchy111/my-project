"""Offline by default. Only --online selects the paid API."""
import argparse
import json
import sys
from uuid import uuid4

from nav_replay.report import export, render
from nav_replay.preview import start
from nav_replay.sources import load, ROOT
from .demo import scripted
from .qwen import Qwen, post
from .session import Session
from .tools import Tools, door_instruction, instruction


def main():
    parser = argparse.ArgumentParser(description="千问工具演练 · 仅模拟 VLN")
    parser.add_argument("--online", action="store_true", help="调用百炼，按请求计费")
    parser.add_argument("--goal", help="在线模式的任务目标")
    parser.add_argument("--frame", type=int, action="append", help="指定归档游标，重复时分别建立独立会话")
    parser.add_argument("--serve", type=int, help="本机只读预览端口")
    parser.add_argument("--allow-upload", action="store_true", help="允许模型请求该帧及运动摘要")
    args = parser.parse_args()
    if args.online and (not args.goal or not args.goal.strip()):
        parser.error("在线模式需要 --goal")
    if not args.online and args.goal is not None:
        parser.error("离线演练只使用固定脚本")
    if args.online and args.frame is not None and not args.allow_upload:
        parser.error("使用在线归档证据需要 --allow-upload")
    cfg = json.loads((ROOT / "versions/v0.6.1/planner.json").read_text(encoding="utf-8"))
    if type(cfg["max_turns"]) is not int or not 1 <= cfg["max_turns"] <= 12:
        parser.error("max_turns 必须在 1 到 12 之间")
    if type(cfg["timeout"]) is not int or not 1 <= cfg["timeout"] <= 120:
        parser.error("timeout 必须在 1 到 120 秒之间")
    archive = load("sync") if args.frame is not None else None
    frames = args.frame or [None]
    if len(frames) != len(set(frames)) or len(frames) > 5:
        parser.error("最多指定五个不重复的帧号")
    guard = door_instruction if args.goal and "棕色木门" in args.goal and "不要进门" in args.goal else instruction
    cases = [Tools(archive, frame, guard) for frame in frames]
    client = Qwen(cfg["model"], cfg["timeout"], post if args.online else scripted(archive is not None))
    goal = args.goal or "演示右转去蓝椅的模拟导航，随后取消并记录。"
    folder = ROOT / "runs/v0.6.1"
    folder.mkdir(parents=True, exist_ok=True)
    folder = folder / uuid4().hex[:12]
    folder.mkdir()
    print(folder, flush=True)
    server = start(args.serve) if args.serve is not None else None
    runs = {}
    ok = True

    def publish(run):
        runs[key] = run
        if server:
            server.page = render(runs, live=True).encode()

    with (folder / "events.jsonl").open("x", encoding="utf-8") as journal:
        for tools in cases:
            key = f"planner · #{tools.frame}" if tools.frame is not None else "planner"
            session = Session(client, tools, journal, cfg["max_turns"], publish)
            ok = session.execute(goal, cfg["prompt"]) and ok
            for event in session.run.events:
                p = event["payload"]
                print(event["sequence"], event["type"], p.get("error", p.get("name", "")), flush=True)
            if any(e["type"] == "planner.failed" for e in session.run.events):
                break
    report = export(runs, folder=folder)
    print(report, flush=True)
    if server:
        from threading import Event
        server.page = report.read_bytes()
        try:
            Event().wait()
        except KeyboardInterrupt:
            server.shutdown()
            server.server_close()
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(f"无法运行 · {exc}")
