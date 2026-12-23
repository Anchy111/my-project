"""One online Qwen → VLN → Qwen experiment. No motion commands."""
import argparse
import json
import math
from pathlib import Path
from time import perf_counter

import requests

from navigate_planner.llm_api import chat, image_part
from navigate_planner.plan import plan
from navigate_planner.verify import prepare
from probe import probe


def review(folder, goal, history=()):
    row = json.loads((folder / "decisions.jsonl").read_text(encoding="utf-8"))
    frame = folder / row["image"]
    decision = row["decision"]
    data = dict(goal=goal, previous_attempts=history, instruction=row["instruction"], mode=decision["mode"],
                stop_prob=decision["stop_prob"], waypoints=decision["waypoints"],
                yaw_deg=[round(math.degrees(p[2]), 1) for p in decision["waypoints"]])
    prompt = """你是导航单帧复核员。结合图像、任务、英文指令和预测评估当前决策。
mode 0直行 1左转 2右转。各点为前向x米、左向y米、相对朝向弧度，正左负右。
yaw_deg为各点朝向换算，不能累加。检查目标方位、位移、转向幅度及停止意图是否协调。
这是动作前的照片，预测未经执行。不可断言实际距离、安全性、已到达或已偏航。
历史尝试使用同一张图，请对比变化。短期轨迹不必一步到达，不能仅凭距离短断言走错。
改写必须保留原目标、方位和停止条件，禁止添加未知地标。不要重复之前的指令。
仅输出JSON，含中文 observation、reason、verdict（CONSISTENT、REVIEW或INCONSISTENT）、
布尔 need_rewrite 和 suggested_instruction（若需要则给简短英文，否则为null）。"""
    return chat([{"role": "system", "content": prompt},
                 {"role": "user", "content": [
                     {"type": "text", "text": json.dumps(data, ensure_ascii=False)},
                     image_part(prepare(frame, goal), frame)]}], structured=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--goal", required=True)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--expected-ts", required=True, type=float)
    parser.add_argument("--online", required=True, action="store_true", help="调用百炼规划并上传图片复核")
    parser.add_argument("--new-test", required=True, action="store_true", help="重置专用 VLN 实例历史")
    args = parser.parse_args()
    start = perf_counter()
    instruction, usage = plan(args.goal, chat)
    report = dict(goal=args.goal, instruction=instruction, plan_usage=usage,
                  plan_ms=round((perf_counter() - start) * 1000), motion_sent=False)
    print(instruction, flush=True)
    with requests.Session() as client:
        client.trust_env = False
        folder = probe(client, "http://127.0.0.1:5803", args.image, instruction,
                       Path("runs"), args.expected_ts)
    output = folder / "joint.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    start = perf_counter()
    answer, usage = review(folder, args.goal)
    report.update(review_ms=round((perf_counter() - start) * 1000),
                  review_usage=usage, review=json.loads(answer["content"]))
    content = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(content, encoding="utf-8")
    print(content)


if __name__ == "__main__":
    main()
