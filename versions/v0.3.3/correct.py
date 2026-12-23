"""Bounded, single-image correction experiment on a dedicated server."""
import argparse
import json
import math
import re
from pathlib import Path
from uuid import uuid4

import requests

from joint_probe import review
from navigate_planner.capture import records
from navigate_planner.llm_api import chat
from navigate_planner.plan import plan
from navigate_planner.prompts import check_instruction
from probe import probe, timestamp


def normalize(text, stop, beside=False):
    text = check_instruction(text)
    if stop and not re.search(r"\bstop\b", text, re.I):
        text = text.rstrip(".") + (". Stop next to it." if beside else ". Stop.")
    return check_instruction(text)


def metrics(row):
    decision = row["decision"]
    points = decision["waypoints"]
    if len(points) != 5 or any(len(p) != 3 or not all(map(math.isfinite, p)) for p in points):
        raise ValueError("无效五点轨迹")
    x, y, yaw = points[-1]
    prob = decision["stop_prob"]
    if not 0 <= prob <= 1:
        raise ValueError("无效停止概率")
    return dict(x_cm=round(100*x, 2), y_left_cm=round(100*y, 2),
                yaw_left_deg=round(math.degrees(yaw), 2), stop_prob=prob)


def similar(a, b):
    """Experimental thresholds for comparing two predictions on identical input."""
    if a["mode"] != b["mode"] or abs(a["stop_prob"] - b["stop_prob"]) > 0.01:
        return False
    for (x,y,t), (u,v,r) in zip(a["waypoints"], b["waypoints"]):
        if math.hypot(x-u, y-v) > 0.02 or abs(math.remainder(t-r, math.tau)) > math.radians(5):
            return False
    return True


def loop(goal, initial, infer, assess, retries, log):
    if not 0 <= retries <= 3:
        raise ValueError("最多允许改写 3 次")
    stop = bool(re.search(r"停下|停止|停住|\bstop\b", goal + " " + initial, re.I))
    beside = bool(re.search(r"旁|next to|beside", goal + " " + initial, re.I))
    instruction = normalize(initial, stop, beside)
    history, seen = [], set()
    previous = None
    for index in range(retries + 1):
        key = re.sub("[^a-z0-9]", "", instruction.lower())
        if key in seen:
            return "REPEATED_INSTRUCTION"
        seen.add(key)
        log("request", attempt=index + 1, instruction=instruction)
        folder, row = infer(instruction, previous)
        if row["instruction"] != instruction or (previous and row["sha256"] != previous["sha256"]):
            raise ValueError("对照输入不一致")
        values = metrics(row)
        delta = {k: round(v-history[-1]["metrics"][k], 8) for k,v in values.items()} if history else {}
        log("prediction", folder=folder.name, metrics=values, delta=delta)
        result, usage = assess(folder, goal, history)
        log("review", result=result, usage=usage)
        verdict = result["verdict"]
        rewrite = result["need_rewrite"]
        if verdict not in ("CONSISTENT", "REVIEW", "INCONSISTENT") or type(rewrite) is not bool:
            raise ValueError("无效复核结果")
        if not rewrite or verdict == "CONSISTENT":
            if previous and verdict == "CONSISTENT" and similar(previous["decision"], row["decision"]):
                log("conflict", reason="复核结论反转但两轮轨迹近似")
                return "MANUAL_REVIEW"
            return "CONSISTENT" if verdict == "CONSISTENT" and not rewrite else "MANUAL_REVIEW"
        if index == retries:
            return "RETRY_LIMIT"
        history.append(dict(instruction=instruction, metrics=values, reason=result["reason"]))
        instruction = normalize(result["suggested_instruction"], stop, beside)
        previous = row


def online_review(folder, goal, history):
    answer, usage = review(folder, goal, history)
    return json.loads(answer["content"]), usage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--goal", required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--retries", type=int, choices=range(4), default=1)
    parser.add_argument("--online", action="store_true", required=True, help="调用百炼，并发送图片")
    parser.add_argument("--new-test", action="store_true", required=True, help="独占测试实例，重置历史")
    parser.add_argument("--expected-ts", type=float, required=True)
    args = parser.parse_args()
    output = Path("runs") / ("loop-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print(output.resolve(), flush=True)

    def log(event, **data):
        line = json.dumps(dict(event=event, **data), ensure_ascii=False, allow_nan=False)
        with (output / "journey.jsonl").open("a", encoding="utf-8") as stream:
            print(line, file=stream)
        print(line, flush=True)

    base = "http://127.0.0.1:5803"
    with requests.Session() as client:
        client.trust_env = False

        def infer(instruction, previous):
            expected = previous["ts"] if previous else args.expected_ts
            folder = probe(client, base, args.image, instruction, output, expected, previous_row=previous)
            row, = records(folder)
            return folder, row

        try:
            if timestamp(client, base) != args.expected_ts:
                raise ValueError("缓存已变化，取消测试")
            initial, usage = plan(args.goal, chat)
            log("plan", goal=args.goal, instruction=initial, usage=usage)
            status = loop(args.goal, initial, infer, online_review, args.retries, log)
            log("end", status=status, motion_sent=False)
        except Exception as exc:
            log("end", status="ERROR", error=type(exc).__name__, motion_sent=False)
            raise


if __name__ == "__main__":
    main()
