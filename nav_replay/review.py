"""Rebuild independent planner sessions from local journals, with no model calls."""
import argparse
import json
from pathlib import Path
from threading import Event

from .events import Recording
from .preview import start
from .report import export
from .sources import ROOT, load


def restore_loop(path, archive):
    """Rebuild the mixed replay from verified capture bytes, without any model calls."""
    rows = {e["payload"]["frame_id"]:e["payload"] for e in archive.events}
    run = None
    folder = None
    with path.open(encoding="utf8") as stream:
        for line in stream:
            e = json.loads(line)
            p = e["payload"]
            if e["mode"] != "traj5_replay":
                raise ValueError("仅支持真实 VLN 归档回放")
            if run is None:
                if e["type"] != "experiment.started" or p["archive"] != archive.run_id:
                    raise ValueError("归档与实验不匹配")
                run = Recording(e["run_id"])
            run.append(e)
            if e["type"]=="task.started":
                folder = None
            if e["type"] in ("navigation.input","navigation.marker","evidence.received"):
                i = p["frame_id"]
                row = rows[i]
                if folder is None:
                    folder = row["folder"]
                if (folder != row["folder"] or p["camera_stamp"] != row["camera_stamp"]
                        or p.get("sha256",row["sha256"]) != row["sha256"]):
                    raise ValueError("任务、时间或图片摘要不符")
                run.images[i] = archive.images[i]
            if e["type"]=="model.prepared":
                for msg in p["body"]["messages"]:
                    if not isinstance(msg["content"],list):
                        continue
                    for part in msg["content"]:
                        if part["type"]=="image_url":
                            img = part["image_url"]["url"]
                            i = img["frame_id"]
                            if i not in run.images or rows[i]["folder"]!=folder or rows[i]["sha256"]!=img["sha256"]:
                                raise ValueError("请求图片与原始记录不符")
    if not run or run.events[-1]["type"]!="experiment.finished":
        raise ValueError("实验记录不完整")
    return {"endpoint":run}


def restore_shadow(path, archive):
    run = Recording(path.parent.name)
    with path.open(encoding="utf8") as journal:
        for line in journal:
            event = json.loads(line)
            if event["mode"] != "shadow" or event["task_id"] != run.run_id:
                raise ValueError("只支持同一任务的纯推理日志")
            run.append(event)
            if event["type"] == "shadow.input":
                payload = event["payload"]
                n = payload["frame_id"]
                if type(n) is not int or n != len(run.images)+1:
                    raise ValueError("输入帧序号不连续")
                raw = (archive / f"{n:06d}.jpg").read_bytes()
                run.image(n, raw, payload["observation"]["sha256"])
    if (not run.events or run.events[0]["type"] != "task.started"
            or not any(e["type"] in ("shadow.ended","system.error") for e in run.events)):
        raise ValueError("纯推理记录不完整")
    return {"shadow":run}


def restore(paths):
    recordings = {}
    archive = None
    for path in paths:
        with path.open(encoding="utf-8") as journal:
            for line in journal:
                event = json.loads(line)
                uid = event["run_id"]
                if event["mode"] != "simulation" or not uid.startswith(("planner-", "endpoint-")):
                    raise ValueError("仅支持模拟导航日志")
                if uid not in recordings:
                    first = "experiment.started" if uid.startswith("endpoint-") else "task.started"
                    if event["type"] != first:
                        raise ValueError("缺少任务开始事件")
                    recordings[uid] = Recording(uid)
                run = recordings[uid]
                run.append(event)
                if event["type"] == "evidence.received" and event["source"] == "archive":
                    archive = archive or load("sync")
                    frame = event["payload"]["frame_id"]
                    if event["payload"]["archive"] != archive.run_id:
                        raise ValueError("归档来源不符")
                    for i in event["payload"].get("frames") or [frame]:
                        run.images[i] = archive.images[i]
                if event["type"] != "tool.completed":
                    continue
                p = event["payload"]
                if p["name"] not in ("get_latest_frame", "get_motion_summary", "get_frame"):
                    continue
                archive = archive or load("sync")
                result = p["result"]
                if result.get("archive",run.events[0]["payload"].get("archive")) != archive.run_id:
                    raise ValueError("同步归档与工具返回来源不符")
                frames = result.get("frames") or [result["frame_id"]]
                for frame in frames:
                    run.images[frame] = archive.images[frame]
    if not recordings:
        raise ValueError("日志为空")
    if len(recordings)>1 and all(r.events[0]["payload"].get("assessment")=="memory_tools"
                                 for r in recordings.values()):
        if any(r.events[-1]["type"]!="experiment.finished" for r in recordings.values()):
            raise ValueError("检索联调日志不完整")
        return recordings
    output = {}
    for run in recordings.values():
        if run.run_id.startswith("endpoint-"):
            if len(recordings) != 1 or run.events[-1]["type"] != "experiment.finished":
                raise ValueError("终点报告需要一份完整独立实验记录")
            return {"endpoint": run}
        if run.events[-1]["type"] != "task.state_changed":
            raise ValueError("会话记录不完整")
        cursor = run.events[0]["payload"].get("cursor")
        name = f"planner · #{cursor}" if cursor else "planner"
        if name in output:
            name += " · " + run.run_id
        output[name] = run
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folders", nargs="+", help="runs/v0.6.1 下的目录名")
    parser.add_argument("--serve", type=int)
    parser.add_argument("--shadow-archive", type=Path, help="第九阶段原始同步图片目录")
    args = parser.parse_args()
    root = (ROOT / "runs/v0.6.1").resolve()
    paths = [(root / key / "events.jsonl").resolve() for key in args.folders]
    if any(path.parent.parent != root for path in paths):
        parser.error("仅支持项目内规划报告目录")
    try:
        if args.shadow_archive and len(paths) != 1:
            parser.error("每次只复盘一份纯推理记录")
        page = export(restore_shadow(paths[0], args.shadow_archive) if args.shadow_archive else restore(paths))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(page, flush=True)
    if args.serve is not None:
        server = start(args.serve)
        server.page = page.read_bytes()
        try:
            Event().wait()
        except KeyboardInterrupt:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
