"""PC simulation: plan once, verify from photos, and retry through TaskManager."""

import hashlib
import json
import time
from pathlib import Path

from PIL import Image

from .examples import select_examples
from .journal import Journal
from .llm_api import chat
from .manager import TaskManager
from .models import Event, State, Task
from .plan import plan
from .qwen_demo import make_sign
from .reviewer import Journey, review
from .verify import prepare

DEMO_GOAL = "沿路经过 301 后在 302 门牌处停下。按沿途与停稳后看到的门牌数字验收。"


def add_photo(memory, path, goal, previous=None):
    """Freeze a selected image in this run before it can be used by a tool."""
    meta = prepare(path, goal)["frame"]
    if meta["sha256"] == previous:
        raise ValueError("补拍与上次图片完全相同，请提供新照片")
    number = len(memory.frames) + 1
    dest = memory.path.parent / f"frame-{number}.{meta['format'].lower()}"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        raise ValueError("读取期间文件发生变化，请重新选择")
    dest.write_bytes(raw)
    memory.frames[number] = dest
    return number


def select_photo(memory, goal, prompt, read, emit, previous=None):
    while True:
        value = read(prompt).strip().strip('"').strip("'")
        if value.lower() == "q":
            raise KeyboardInterrupt
        if not value:
            return None
        try:
            return add_photo(memory, Path(value), goal, previous)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            emit(f"图片不可用：{exc}")


def run_session(goal, root, *, demo=False, ask=chat, read=input, emit=print):
    journal = Journal(root)
    folder = journal.path.parent
    memory = Journey(folder / "journey.jsonl", {})
    emit(f"[日志] {folder.resolve()}")
    emit(f"[规划] 匹配 {len(select_examples(goal))} 条历史示例，正在生成英文指令…")
    instruction, plan_usage = plan(goal, ask)
    task = Task(folder.name, goal, instruction, max_retries=1 if demo else 2)
    manager = TaskManager(task)
    usage = [plan_usage]
    sequence = 0

    def send(kind, source, **data):
        nonlocal sequence
        sequence += 1
        event = Event(task.task_id, manager.round_id, str(sequence), kind, source, data)
        change = manager.handle(event)
        journal.append(event, change, manager.round_id, manager.instructions[-1])
        emit(f"[{change.after.value}] {change.reason}")

    def sign(number):
        path = folder / f"frame-{len(memory.frames) + 1}.png"
        make_sign(path, number)
        memory.frames[len(memory.frames) + 1] = path
        return len(memory.frames)

    send("start", "qwen", goal=goal, usage=plan_usage, demo=demo)
    last_hash = None
    while manager.state in (State.NAVIGATING, State.NEED_EVIDENCE):
        recheck = manager.state == State.NEED_EVIDENCE
        if not recheck:
            emit(f"[模拟 VLN · 第 {manager.round_id} 轮] {manager.instructions[-1]}")
            send("navigation_end", "mock_vln")
            send("stopped", "mock_robot")
        trace = {"usage": [], "tools": []}
        kind = "recheck" if recheck else "verdict"
        try:
            if not recheck:
                history = []
                if demo and manager.round_id == 1:
                    history = [sign(301), sign(302)]
                elif not demo:
                    for _ in range(3):
                        frame = select_photo(memory, goal, "沿途照片路径（按先后输入，回车结束）：", read, emit)
                        if frame is None:
                            break
                        history.append(frame)
                if history:
                    memory.write_journey_log(f"第 {manager.round_id} 轮途中采样，按时间排列。", history)
            if demo:
                if recheck:
                    send(kind, "simulation", error="missing_evidence")
                    break
                current = sign(303 if manager.round_id == 1 else 302)
            else:
                current = select_photo(memory, goal, "补拍照片路径（回车取消）：" if recheck else
                                       "停稳后照片路径（回车取消）：", read, emit,
                                       last_hash if recheck else None)
                if current is None:
                    send("cancel", "operator")
                    break
            emit(f"[验收] 当前帧 {current}，千问可按需查阅本次任务的路程日志和历史帧。")
            started = time.monotonic()
            reply, ids = review(goal, current, memory, use_memory=True, trace=trace, ask=ask)
            elapsed = round(time.monotonic() - started, 3)
            last_hash = reply["frame_sha256"]
            for call in trace["tools"]:
                emit(f"[工具] {call['name']} {call['args']}")
            emit(f"[{reply['verdict']}] {reply['observation']}")
            memory.write_journey_log(f"第 {manager.round_id} 轮，帧 {current} 停稳观察："
                                     + reply["observation"], ids)
        except (EOFError, KeyboardInterrupt):
            send("cancel", "operator")
            break
        except (ValueError, OSError, KeyError, TypeError, AttributeError, Image.DecompressionBombError) as exc:
            send(kind, "validator", error="invalid_response", **trace)
            emit(f"[异常] {exc}")
            break
        finally:
            usage.extend(trace["usage"])
        send(kind, "qwen", frames=ids, latency_s=elapsed, **reply, **trace)

    total = sum(u.get("total_tokens", 0) for u in usage)
    summary = {"goal": goal, "state": manager.state.value, "rounds": manager.round_id,
               "instructions": manager.instructions, "reported_tokens": total, "simulation": True}
    (folder / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    emit(f"结果：{manager.state.value}，共 {manager.round_id} 轮，已返回用量 {total} token。")
    return manager.state
