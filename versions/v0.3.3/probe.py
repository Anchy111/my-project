"""One-shot PC image probe. Only for a dedicated, idle traj5 test server."""

import argparse
import hashlib
import io
import json
import time
from pathlib import Path
from uuid import uuid4

import requests
from PIL import Image

from navigate_planner.capture import decode, finite, get, now, records
from navigate_planner.gallery import gallery


def validate_cache(before, frame, result, raw, instruction):
    if frame is None or not finite(frame["ts"]) or frame["ts"] == before:
        raise ValueError("缓存未更新")
    received, ext, size = decode(frame)
    if received != raw or frame["instruction"] != instruction:
        raise ValueError("缓存中的输入与本次请求不匹配")
    for key in ("waypoints", "stop_prob", "mode", "rem_est", "trajectory"):
        if key in result and frame["decision"].get(key) != result[key]:
            raise ValueError(f"缓存决策与直接推理结果不同：{key}")
    return ext, size


def timestamp(client, base):
    frame = get(client, base, "/frame")
    if frame is None:
        return None
    if not finite(frame["ts"]):
        raise ValueError("缺少有效缓存时间戳")
    return frame["ts"]


def probe(client, base, image, instruction, output, expected_ts=None, *, previous_row=None):
    raw = image.read_bytes()
    with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG")) as im:
        im.load()
        mime = Image.MIME[im.format]
    if not instruction.strip():
        raise ValueError("缺少导航指令")
    health = get(client, base, "/health")
    cfg = get(client, base, "/config")["config"]
    if health.get("model_loaded") is not True or cfg["policy"] != "traj5":
        raise ValueError("traj5 未就绪")
    before = timestamp(client, base)
    if expected_ts is not None and before != expected_ts:
        raise ValueError("服务器出现其他帧，取消测试")
    if previous_row is not None:
        if before is None or previous_row["ts"] != before or previous_row["sha256"] != hashlib.sha256(raw).hexdigest():
            raise ValueError("上轮帧已改变，停止纠错")
    elif before is not None and time.time() - before < 60:
        raise ValueError("缓存较新，取消主动测试")
    time.sleep(2)
    if timestamp(client, base) != before:
        raise ValueError("缓存发生变化，取消主动测试")
    folder = output / ("probe-" + uuid4().hex[:10])
    (folder / "frames").mkdir(parents=True)
    print(f"测试目录：{folder.resolve()}", flush=True)
    start = now()
    t0 = time.perf_counter()
    response = client.post(base + "/navigate", timeout=(5, 120), allow_redirects=False,
                           files={"image": ("frame." + mime.split("/")[1], raw, mime)},
                           data={"data": json.dumps({"instruction": instruction, "reset": True})})
    elapsed = round((time.perf_counter() - t0) * 1000, 2)
    if response.status_code != 200:
        raise ValueError(f"POST /navigate HTTP {response.status_code}：{response.text[:240]}")
    result = response.json()
    (folder / "navigate.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    if result["status"] != "ok" or len(result["waypoints"]) != 5:
        raise ValueError("未返回有效的五点轨迹")
    frame = get(client, base, "/frame")
    ext, size = validate_cache(before, frame, result, raw, instruction)
    row = dict(frame_id=1, ts=frame["ts"], received_at=now(), image=f"frames/000001.{ext}",
               size=size, sha256=hashlib.sha256(raw).hexdigest(), instruction=instruction,
               decision=frame["decision"])
    (folder / row["image"]).write_bytes(raw)
    (folder / "decisions.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    stats = dict(simulated=False, source="pc_image", started_at=start, ended_at=now(),
                 config=cfg, previous_ts=before, saved=1, duplicates=0, roundtrip_ms=elapsed,
                 infer_time_ms=result["infer_time_ms"], cache_verified=True)
    (folder / "session.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    list(records(folder))
    print("推理与缓存一致，往返耗时(ms)：", elapsed)
    print(json.dumps({k: result.get(k) for k in ("infer_time_ms", "stop_prob", "rem_est", "mode", "waypoints")}))
    print("回放：", gallery(folder, stats))
    return folder


def main():
    parser = argparse.ArgumentParser(description="上传单张照片到专用 VLN 测试实例，重置服务端模型历史")
    parser.add_argument("--port", type=int, default=5803)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--instruction", required=True)
    parser.add_argument("--new-test", action="store_true", required=True, help="确认独占测试服务并开始新任务")
    parser.add_argument("--expected-ts", type=float)
    args = parser.parse_args()
    try:
        with requests.Session() as client:
            client.trust_env = False
            probe(client, f"http://127.0.0.1:{args.port}", args.image, args.instruction,
                  Path("runs"), args.expected_ts)
    except (OSError, requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"测试未通过：{exc}") from None


if __name__ == "__main__":
    main()
