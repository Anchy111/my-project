"""Run scripted VLN, motion feedback and verifier events without devices or API calls."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .journal import Journal
from .manager import TaskManager
from .models import Event, State, Task


SCENARIOS = Path(__file__).resolve().parents[1] / "scenarios"
SOURCES = {
    "navigation_end": "mock_vln",
    "stopped": "mock_robot",
    "stop_timeout": "mock_watchdog",
    "cancel": "operator",
    "verdict": "mock_verifier",
    "recheck": "mock_verifier",
}


def load_scenario(path: Path):
    with path.open(encoding="utf-8-sig") as f:
        spec = json.load(f)
    task = Task(**spec["task"])
    events = [Event(task.task_id, 0, "start", "start", "replay", asdict(task))]
    if not isinstance(spec["events"], list):
        raise ValueError("events 必须是数组")
    for index, raw in enumerate(spec["events"], 1):
        if not isinstance(raw, dict):
            raise ValueError(f"事件 {index} 必须是对象")
        data = raw.copy()
        kind = data.pop("kind")
        event_id = data.pop("event_id", f"e{index}")
        number = data.pop("round_id")
        if kind not in SOURCES or type(number) is not int or number < 1:
            raise ValueError(f"事件 {index} 类型或轮次无效")
        if not isinstance(event_id, str) or not event_id.strip() or event_id == "start":
            raise ValueError(f"事件 {index} 编号无效")
        events.append(Event(task.task_id, number, event_id, kind, SOURCES[kind], data))
    expected = spec.get("expected")
    if expected is not None:
        State(expected["state"])
        if type(expected["rounds"]) is not int or expected["rounds"] < 1:
            raise ValueError("expected.rounds 必须为正整数")
    return task, events, expected


def replay(task: Task, events: list[Event], journal: Journal, emit=print):
    manager = TaskManager(task)
    emit(f"[离线模拟] {task.goal}")
    for event in events:
        change = manager.handle(event)
        instruction = manager.instructions[-1] if manager.instructions else ""
        journal.append(event, change, manager.round_id, instruction)
        tag = "忽略" if change.ignored else change.after.value
        emit(f"  [{tag}] {change.reason}")
        if change.ignored:
            continue
        if event.kind in ("verdict", "recheck"):
            emit(f"    模拟判断：{event.data.get('observation', '')}  证据帧 {event.data.get('frames')}")
        if change.command == "start_navigation":
            emit(f"  第 {manager.round_id} 轮指令：{instruction}")
    emit(f"结果：{manager.state.value}  |  共 {manager.round_id} 轮")
    emit(f"日志：{journal.path}")
    return manager


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="VLN 离线任务回放，不连接机器人或外部 API")
    parser.add_argument("scenario", nargs="?", type=Path, default=SCENARIOS / "wrong_door.json",
                        help="场景 JSON 路径，默认演示走错房门后纠错")
    parser.add_argument("--output", type=Path, default=Path("runs"), help="日志根目录")
    args = parser.parse_args(argv)
    try:
        task, events, expected = load_scenario(args.scenario)
        manager = replay(task, events, Journal(args.output))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(f"无法回放：{exc}")
    if manager.state in (State.NAVIGATING, State.STOPPING, State.VERIFYING, State.NEED_EVIDENCE):
        print("场景未结束，缺少后续事件。停止超时需显式提供 stop_timeout。")
        return 1
    if expected is not None:
        if manager.state != expected["state"] or manager.round_id != expected["rounds"]:
            print(f"与场景预期不符：{expected}")
            return 1
        print("回放与预期一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
