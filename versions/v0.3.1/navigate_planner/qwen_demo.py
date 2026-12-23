"""PC-only experiment. The signs are synthetic and the robot events are scripted."""

import argparse
import json
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .journal import Journal
from .llm_api import chat, image_part, verify_image
from .manager import TaskManager
from .models import Event, State, Task
from .prompts import schema, system_prompt
from .verify import prepare, validate_reply


TOOLS = [schema("get_frames", [1, 2])]


def make_sign(path, number):
    photo = Image.new("RGB", (480, 320), "#f4f1ec")
    draw = ImageDraw.Draw(photo)
    draw.rounded_rectangle((42, 62, 438, 258), radius=14, fill="#233449")
    try:
        font = ImageFont.truetype("arial.ttf", 126)
    except OSError:
        font = ImageFont.load_default(size=126)
    draw.text((240, 160), str(number), font=font, anchor="mm", fill="white")
    photo.save(path)


def frame_ids(call):
    fn = call["function"]
    if call["type"] != "function" or fn["name"] != "get_frames":
        raise ValueError("拒绝未注册的工具")
    args = json.loads(fn["arguments"])
    if not isinstance(args, dict) or set(args) != {"ids"}:
        raise ValueError("工具参数无效")
    ids = args["ids"]
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 2
            or any(type(i) is not int or i not in (1, 2) for i in ids)):
        raise ValueError("帧编号超出本轮范围")
    return sorted(set(ids))


def review_with_history(request, paths, usage):
    messages = [{"role": "system", "content": system_prompt("verifier", request["goal"])},
                {"role": "user", "content": (
        f"原始目标：{request['goal']}。请调用 get_frames 同时读取历史帧 1、2，"
        "以便稍后对照停稳后的新图判断是否走过目标。")}]
    message, counts = chat(messages, tools=TOOLS)
    usage.append(counts)
    calls = message.get("tool_calls") or []
    if len(calls) != 1:
        raise ValueError("预期一次历史帧工具调用")
    ids = frame_ids(calls[0])
    print("PC 执行 get_frames，读取历史帧", ids)
    messages.extend([
        {"role": "assistant", "content": message.get("content") or "", "tool_calls": calls},
        {"role": "tool", "tool_call_id": calls[0]["id"],
         "content": json.dumps({"loaded": ids, "images_in_next_message": True})},
    ])
    content = []
    for i in ids:
        content.append({"type": "text", "text": f"历史帧 {i}"})
        content.append(image_part(prepare(paths[i], request["goal"]), paths[i]))
    content.extend([
        {"type": "text", "text": "最后这张是当前停稳后的帧 3，请在 observation 中说明先后读到的数字。"
         + json.dumps(request, ensure_ascii=False)},
        image_part(request, paths[3]),
    ])
    messages.append({"role": "user", "content": content})
    message, counts = chat(messages, structured=True)
    usage.append(counts)
    return json.loads(message["content"]), ids + [3]


def run():
    task = Task("sign-demo", "仅核对停稳后看到的门牌数字是否为 302。", "go to room 302", 1)
    manager = TaskManager(task)
    journal = Journal(Path("runs"))
    print("实验目录：", journal.path.parent)
    paths = {}
    for index, sign in enumerate((301, 302, 303, 302), 1):
        paths[index] = journal.path.parent / f"frame-{index}.png"
        make_sign(paths[index], sign)

    def send(kind, source, **data):
        number = manager.round_id
        event = Event(task.task_id, number, f"{number}-{kind}", kind, source, data)
        change = manager.handle(event)
        journal.append(event, change, manager.round_id, manager.instructions[-1])
        print(change.after.value, change.reason)

    send("start", "simulation", goal=task.goal)
    while manager.state == State.NAVIGATING:
        print("模拟执行：", manager.instructions[-1])
        send("navigation_end", "mock_vln")
        send("stopped", "mock_robot")
        index = 3 if manager.round_id == 1 else 4
        request = prepare(paths[index], task.goal)
        started = time.monotonic()
        usage = []
        try:
            if index == 3:
                reply, frames = review_with_history(request, paths, usage)
            else:
                reply, counts = verify_image(request, paths[index])
                usage.append(counts)
                frames = [index]
            verdict = validate_reply(request, reply)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            send("verdict", "validator", error="invalid_response", usage=usage)
            raise SystemExit(f"验收失败，已停止模拟：{exc}") from None
        print(verdict.value, reply["observation"], "用量：", usage)
        send("verdict", "qwen", frames=frames, verdict=verdict.value,
             observation=reply["observation"], next_instruction=reply.get("next_instruction"),
             frame_sha256=reply["frame_sha256"], usage=usage,
             latency_s=round(time.monotonic() - started, 3))
    if manager.state != State.COMPLETED or manager.round_id != 2:
        raise SystemExit("未达到两轮纠错预期，保留日志供复核")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="将合成数字图发送到百炼，最多三次请求，无真机控制")
    parser.add_argument("--online", action="store_true", required=True)
    parser.parse_args()
    run()
