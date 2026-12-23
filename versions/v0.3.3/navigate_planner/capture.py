"""Read-only polling and local storage for the traj5 /frame contract."""

import base64
import hashlib
import io
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import requests
from PIL import Image


def now():
    return datetime.now(timezone.utc).isoformat()


def get(client, base, route):
    if route not in ("/health", "/config", "/frame"):
        raise ValueError("仅允许读取健康状态、配置和推理帧")
    response = client.get(base + route, timeout=5, allow_redirects=False)
    if route == "/frame" and response.status_code == 503:
        payload = response.json()
        if isinstance(payload, dict) and payload.get("error") == "no frame yet":
            return None
    if response.status_code != 200:
        raise ValueError(f"{route} HTTP {response.status_code}")
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("缺少 JSON 对象")
    return data


def finite(n):
    return type(n) in (int, float) and math.isfinite(n)


def decode(data):
    decision = data["decision"]
    if not isinstance(data["instruction"], str) or not isinstance(decision, dict):
        raise ValueError("指令或决策格式错误")
    points = decision.get("waypoints")
    if (not isinstance(points, list) or len(points) != 5 or
            any(not isinstance(p, list) or len(p) != 3 or not all(map(finite, p)) for p in points)):
        raise ValueError("traj5 轨迹应包含五个三元组")
    prob = decision.get("stop_prob")
    if not finite(prob) or not 0 <= prob <= 1:
        raise ValueError("停止概率无效")
    raw = base64.b64decode(data["image_b64"], validate=True)
    with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG")) as image:
        image.load()
        suffix = "jpg" if image.format == "JPEG" else "png"
        size = image.size
    return raw, suffix, size


def describe(row):
    d = row["decision"]
    return (f"#{row['frame_id']:06d}  {row['instruction']}  "
            f"stop={d.get('stop_prob')}  remaining={d.get('rem_est')}  mode={d.get('mode')}")


def capture(base, root, *, polls, interval, simulated, emit=print):
    with requests.Session() as client:
        client.trust_env = False
        health = get(client, base, "/health")
        if health.get("model_loaded") is not True:
            raise ValueError("模型未加载")
        config = get(client, base, "/config")["config"]
        if not isinstance(config, dict) or config.get("policy") != "traj5":
            raise ValueError("服务未声明 traj5")
        folder = root / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8])
        (folder / "frames").mkdir(parents=True)
        emit(f"会话目录：{folder.resolve()}")
        stats = dict(simulated=simulated, started_at=now(), config=config, polls=0,
                     saved=0, duplicates=0, waiting=0, errors=0, interrupted=False)
        seen = set()
        with ((folder / "decisions.jsonl").open("x", encoding="utf-8") as log,
              (folder / "journey.jsonl").open("x", encoding="utf-8") as history):
            try:
                while polls is None or stats["polls"] < polls:
                    if stats["polls"]:
                        time.sleep(interval)
                    stats["polls"] += 1
                    try:
                        data = get(client, base, "/frame")
                        if data is None:
                            stats["waiting"] += 1
                            if stats["waiting"] == 1:
                                emit("服务已就绪，等待首次推理…")
                            continue
                        ts = data["ts"]
                        if not finite(ts):
                            raise ValueError("无效时间戳")
                        if ts in seen:
                            stats["duplicates"] += 1
                            continue
                        raw, suffix, size = decode(data)
                        number = stats["saved"] + 1
                        row = dict(frame_id=number, ts=ts, received_at=now(),
                                   image=f"frames/{number:06d}.{suffix}", size=size,
                                   sha256=hashlib.sha256(raw).hexdigest(),
                                   instruction=data["instruction"], decision=data["decision"])
                        line = json.dumps(row, ensure_ascii=False, allow_nan=False)
                    except (requests.RequestException, ValueError, TypeError, KeyError, OverflowError,
                            OSError, Image.DecompressionBombError) as exc:
                        stats["errors"] += 1
                        msg = f"轮询 {stats['polls']} 跳过异常帧：{exc}"
                        emit(msg)
                        with (folder / "system.log").open("a", encoding="utf-8") as errors:
                            errors.write(f"{now()} {msg}\n")
                        continue
                    (folder / row["image"]).write_bytes(raw)
                    log.write(line + "\n")
                    log.flush()
                    history.write(json.dumps({"note": "推理记录 " + describe(row),
                                              "frames": [number]}, ensure_ascii=False) + "\n")
                    history.flush()
                    seen.add(ts)
                    stats["saved"] += 1
                    emit(describe(row))
            except KeyboardInterrupt:
                stats["interrupted"] = True
            finally:
                stats["ended_at"] = now()
                (folder / "session.json").write_text(
                    json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
        return folder, stats


def records(folder: Path):
    """Read and verify the original bytes without contacting a server."""
    with (folder / "decisions.jsonl").open(encoding="utf-8") as stream:
        for expected, line in enumerate(stream, 1):
            row = json.loads(line)
            if row["frame_id"] != expected or row["image"] not in (
                f"frames/{expected:06d}.jpg", f"frames/{expected:06d}.png"
            ):
                raise ValueError("帧索引无效")
            if hashlib.sha256((folder / row["image"]).read_bytes()).hexdigest() != row["sha256"]:
                raise ValueError(f"第 {expected} 帧与记录不符")
            yield row


def load_history(folder: Path):
    """Expose recorded frames as V0.2 Journey evidence; never assert a stopped pose."""
    from .reviewer import Journey
    return Journey(folder / "journey.jsonl",
                   {row["frame_id"]: folder / row["image"] for row in records(folder)})
