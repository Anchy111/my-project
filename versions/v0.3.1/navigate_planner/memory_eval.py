"""Paired synthetic experiment with optional history. No robot connection."""

import argparse
import json
from pathlib import Path
import time

from .journal import Journal
from .manager import TaskManager
from .models import Event, Task
from .qwen_demo import make_sign
from .reviewer import Journey, review


CASES = {
    "visible": ("仅确认当前门牌为 302。", [301, 302], "CORRECT"),
    "overshoot": ("仅确认当前门牌为 302。", [301, 302, 303], "INCORRECT"),
    "route_ok": ("途中需要经过 302，并且当前停在 303。两个条件都要验证。",
                 [301, 302, 303], "CORRECT"),
    "route_wrong": ("途中需要经过 302，并且当前停在 303。两个条件都要验证。",
                    [301, 304, 303], "INCORRECT"),
}


def evaluate(root, name, enabled, reviewer=review):
    goal, numbers, expected = CASES[name]
    task = Task(name, goal, goal, max_retries=0)
    manager = TaskManager(task)
    journal = Journal(root)
    directory = journal.path.parent
    paths = {}
    for i, number in enumerate(numbers, 1):
        paths[i] = directory / f"{i}.png"
        make_sign(paths[i], number)
    current = len(paths)
    memory = Journey(directory / "journey.jsonl", paths)
    memory.write_journey_log("从起点到停车前依次经过的所有门牌，每个门牌一帧，号码待核实。",
                             list(range(1, current)))

    def send(kind, source, **data):
        event = Event(name, manager.round_id, kind, kind, source, data)
        change = manager.handle(event)
        journal.append(event, change, manager.round_id, goal)

    send("start", "simulation", goal=goal)
    send("navigation_end", "mock_vln")
    send("stopped", "mock_robot")
    trace = {"usage": [], "tools": []}
    start = time.monotonic()
    try:
        reply, frames = reviewer(goal, current, memory, use_memory=enabled, trace=trace)
    except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
        send("verdict", "validator", error="invalid_response", **trace)
        raise ValueError(f"{name} 验收失败，已停止。日志 {journal.path}。{exc}") from None
    elapsed = round(time.monotonic() - start, 3)
    send("verdict", "qwen", frames=frames, latency_s=elapsed, **reply, **trace)
    memory.write_journey_log(reply["observation"], frames)
    return {"case": name, "memory": enabled, "expected": expected,
            "actual": reply["verdict"], "matched": reply["verdict"] == expected,
            "state": manager.state.value, "tools": trace["tools"],
            "requests": len(trace["usage"]), "seconds": elapsed,
            "tokens": sum(u["total_tokens"] for u in trace["usage"]),
            "log": str(journal.path.relative_to(root))}


def main():
    parser = argparse.ArgumentParser(description="用合成门牌比较开关历史工具时的验收表现")
    parser.add_argument("--online", action="store_true", required=True)
    parser.add_argument("--case", choices=CASES)
    args = parser.parse_args()
    root = Journal(Path("runs")).path.parent
    print("结果目录", root, flush=True)
    rows = []
    for name in ([args.case] if args.case else CASES):
        for enabled in (False, True):
            try:
                row = evaluate(root, name, enabled)
            except ValueError as exc:
                raise SystemExit(str(exc)) from None
            rows.append(row)
            (root / "report.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False),
                                               encoding="utf-8")
            print(row, flush=True)
    for enabled in (False, True):
        group = [r for r in rows if r["memory"] == enabled]
        print("历史工具", enabled, "匹配", sum(r["matched"] for r in group), "/", len(group),
              "总 token", sum(r["tokens"] for r in group))


if __name__ == "__main__":
    main()
