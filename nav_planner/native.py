"""Stage 18. Preview the deployed Go2 client's S2 intents, without actuation."""
import argparse
import math
import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
from uuid import uuid4
import zlib

from nav_replay.events import Recording
from nav_replay.sources import ROOT
from .traj5 import STOP_THRESHOLD, finite


FIXTURE_ACTIONS = (None, [2, 2], [3, 3], [1], None, None)


def command(device, socket=None):
    host = json.loads(device.read_text(encoding="utf8"))["ssh"]
    if not re.fullmatch(r"[a-zA-Z0-9_][\w.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
        raise ValueError("设备配置需要 user@host")
    worker = (ROOT / "versions/v0.6.1/native_preview.py").read_text(encoding="utf8")
    protocol = Path(__file__).with_name("traj5.py").read_text(encoding="utf8")
    source = ("import sys,types\n"
              "protocol=types.ModuleType('nav_planner.traj5')\n"
              "sys.modules[protocol.__name__]=protocol\n"
              f"exec({protocol!r},protocol.__dict__)\n" + worker)
    encoded = base64.b64encode(zlib.compress(source.encode())).decode()
    bootstrap = f"import base64,zlib;exec(zlib.decompress(base64.b64decode('{encoded}')))"
    remote = ("source ~/wxj/dog_env.sh </dev/null >&2 && "
              "export CYCLONEDDS_URI=file://$HOME/wxj/go2lidar_planner/cyclonedds_eth0.xml && "
              "export LD_PRELOAD=/usr/lib/aarch64-linux-gnu/libgomp.so.1 && "
              "exec timeout 3600 python3 -B -u -c " + shlex.quote(bootstrap))
    options = ["-S", str(socket)] if socket else []
    return ["ssh", "-T", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=6",
            "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2",
            *options, host, remote]


def request_for(args):
    if args.instruction is None:
        if args.allow_upload or args.exclusive or args.expected_ts is not None:
            raise ValueError("在线预览需要指令")
        return dict(online=False, frames=6)
    text = args.instruction.strip()
    if not text or len(text) > 500 or not text.isprintable():
        raise ValueError("指令无效")
    if not (args.exclusive and args.allow_upload and args.expected_ts):
        raise ValueError("请明确允许图片上传、确认独占并指定缓存时间")
    expected = None if args.expected_ts == "empty" else float(args.expected_ts)
    if expected is not None and not finite(expected):
        raise ValueError("无效缓存时间")
    if not 1 <= args.frames <= 30:
        raise ValueError("预览仅支持 1 到 30 帧")
    return dict(online=True, instruction=text, expected=expected, frames=args.frames)


def validate(row, index, hits, online):
    if row["motion_sent"] is not False or row["index"] != index:
        raise ValueError("预览回执异常")
    pred = row["prediction"]
    prob = pred["stop_prob"]
    if not finite(prob) or not 0 <= prob <= 1:
        raise ValueError("停止概率异常")
    hits = hits + 1 if prob > STOP_THRESHOLD else 0
    if online and (pred["reset"] is not (index == 1) or pred["hits"] != hits):
        raise ValueError("推理历史不一致")
    intent = row["intent"]
    topic = intent["topic"]
    if hits >= 2:
        if intent != {"topic": "/polar_stop", "data": True}:
            raise ValueError("停止建议与原客户端不一致")
    elif topic == "/polar_goal":
        if len(intent["world"]) != 3 or not all(map(finite, intent["world"])):
            raise ValueError("世界坐标异常")
    elif topic == "/polar_decision":
        data = intent["data"]
        if data["type"] != "discrete" or not data["actions"] or any(
                type(v) is not int or v not in (1, 2, 3) for v in data["actions"]):
            raise ValueError("离散动作异常")
    else:
        raise ValueError("意外预览话题")
    if not online:
        actions = FIXTURE_ACTIONS[index - 1]
        if actions:
            if topic != "/polar_decision" or intent["data"]["actions"] != actions:
                raise ValueError("原生离散动作与样例不符")
        elif index < 6:
            if (topic != "/polar_goal" or intent["slots"] != [5, 4, 3, 2]
                    or math.dist(intent["world"], [1, 4, math.pi / 2]) > 1e-6):
                raise ValueError("原生目标与样例不符")
        if (hits == 2) != (index == 6):
            raise ValueError("原生停止轮次与样例不符")
    return hits


def preview(cmd, request, record, launch=subprocess.Popen):
    hits = count = 0
    with launch(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        try:
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.close()
            for line in proc.stdout:
                if hits >= 2 or count >= request["frames"]:
                    raise ValueError("预览结束后仍收到结果")
                row = json.loads(line)
                count += 1
                hits = validate(row, count, hits, request["online"])
                record("native.preview", row)
            if proc.wait() or (count < request["frames"] and hits < 2):
                raise RuntimeError("狗端预览中断，未收到完整回执")
        finally:
            if proc.poll() is None:
                proc.terminate()
    return "stop_candidate" if hits >= 2 else "preview_limit"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=Path, required=True)
    parser.add_argument("--socket", type=Path)
    parser.add_argument("--instruction")
    parser.add_argument("--exclusive", action="store_true")
    parser.add_argument("--allow-upload", action="store_true")
    parser.add_argument("--expected-ts")
    parser.add_argument("--frames", type=int, default=2)
    args = parser.parse_args()
    try:
        request = request_for(args)
        cmd = command(args.device, args.socket)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
    run = Recording(uuid4().hex[:12])
    folder = ROOT / "runs/v0.6.1" / run.run_id
    folder.mkdir(parents=True)
    print(folder, flush=True)
    operation = uuid4().hex

    def record(kind, payload):
        run.emit("go2" if kind == "native.preview" else "pc", kind, payload,
                 mode="native_preview" if request["online"] else "simulation",
                 operation_id=operation, task_id=run.run_id, round_id=1,
                 correlation_id=operation, stamp=datetime.now(timezone.utc).isoformat())
        with (folder / "events.jsonl").open("a", encoding="utf8") as log:
            print(json.dumps(run.events[-1], ensure_ascii=False), file=log)
        print(kind, run.events[-1]["payload"].get("intent", run.events[-1]["payload"]), flush=True)

    record("native.requested", request)
    try:
        status = preview(cmd, request, record)
    except (Exception, KeyboardInterrupt) as exc:
        record("native.failed", dict(reason=type(exc).__name__,
                                     detail=str(exc) if type(exc) in (ValueError, RuntimeError) else ""))
        return 1
    record("native.finished", dict(status=status, motion_sent=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
