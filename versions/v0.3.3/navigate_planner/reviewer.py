"""Bounded, read-only Qwen tool loop. Only the host commits validated observations."""

import json
from pathlib import Path

from .llm_api import chat, image_part
from .prompts import schema, system_prompt
from .verify import prepare, validate_reply


class Journey:
    """One local file and a host-supplied frame allowlist per task."""

    def __init__(self, path: Path, frames: dict[int, Path]):
        self.path = path
        self.frames = frames

    def write_journey_log(self, note, ids):
        if not isinstance(note, str) or not note.strip() or not ids:
            raise ValueError("缺少观察或证据")
        if any(type(i) is not int or i not in self.frames for i in ids):
            raise ValueError("无效证据")
        row = {"note": note[:500], "frames": ids}
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    def read_journey_log(self):
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as stream:
            return [json.loads(line) for line in stream if line.strip()][-8:]


def text_part(value):
    return {"type": "text", "text": value}


def review(goal, current_id, memory, *, use_memory, trace, ask=chat):
    """Inspect the current frame first. Older frames are loaded only on request."""
    current = memory.frames[current_id]
    request = prepare(current, goal)
    # Bind the response to the synchronous request locally. The model only
    # needs to identify the current frame, not transcribe a 64-character digest.
    prompt = (
        f"目标：{goal}\n当前停稳图编号 {current_id}。"
        "若只要求当前门牌或物体，绝不查询历史，直接根据当前图作答。"
        "若要求经过某处，需要历史证据。证据不全返回 UNCERTAIN。"
        "返回 JSON 对象，字段 current_id（当前图编号，整数）、verdict"
        "（CORRECT、INCORRECT、UNCERTAIN）、observation（说明证据）。"
        "仅 INCORRECT 时必须另加顶层 next_instruction 字段给出新的非空导航指令。"
    )
    messages = [{"role": "system", "content": system_prompt("verifier", goal)},
        {"role": "user", "content": [
            text_part(prompt),
            image_part(request, current)]}]
    allowed = set()
    loaded = []
    log_read = False
    for turn in range(3):
        tools = []
        if use_memory and turn < 2:
            if not log_read:
                tools.append(schema("read_journey_log"))
            if allowed and not loaded:
                tools.append(schema("get_frames", allowed))
        message, counts = ask(messages, tools=tools or None, structured=not tools)
        trace["usage"].append(counts)
        calls = message.get("tool_calls")
        if not calls:
            reply = json.loads(message["content"])
            if (not isinstance(reply, dict) or type(reply.get("current_id")) is not int
                    or reply["current_id"] != current_id):
                raise ValueError("当前帧编号不匹配")
            reply = {k: reply[k] for k in ("observation", "verdict", "next_instruction") if k in reply}
            reply["frame_sha256"] = request["frame"]["sha256"]
            validate_reply(request, reply)
            return reply, loaded + [current_id]
        if not tools or len(calls) != 1:
            raise ValueError("超出工具预算")
        call = calls[0]
        fn = call["function"]
        name = fn["name"]
        if call["type"] != "function" or name not in {t["function"]["name"] for t in tools}:
            raise ValueError("未授权的工具")
        args = json.loads(fn["arguments"])
        images = []
        if name == "read_journey_log":
            if args != {}:
                raise ValueError("读取日志不接受路径参数")
            result = memory.read_journey_log()
            allowed = {i for row in result for i in row["frames"]
                       if i in memory.frames and i < current_id}
            log_read = True
        else:
            if not isinstance(args, dict) or set(args) != {"ids"}:
                raise ValueError("帧查询只能指定 ids")
            ids = args["ids"]
            if (not isinstance(ids, list) or not 1 <= len(ids) <= 3
                    or any(type(i) is not int or i not in allowed for i in ids)):
                raise ValueError("只允许访问本任务已记录的历史帧")
            loaded = sorted(set(ids))
            for i in loaded:
                path = memory.frames[i]
                images.extend([text_part(f"历史帧 {i}，拍摄于当前图之前"),
                               image_part(prepare(path, goal), path)])
            result = {"historical_frames": loaded, "images_in_next_message": True}
        trace["tools"].append({"name": name, "args": args})
        messages.extend([
            {"role": "assistant", "content": message.get("content") or "", "tool_calls": calls},
            {"role": "tool", "tool_call_id": call["id"],
             "content": json.dumps(result, ensure_ascii=False)},
        ])
        if images:
            images.append(text_part("以上是历史画面。请核对最初的当前图。" + prompt))
            messages.append({"role": "user", "content": images})
    raise ValueError("超出验收调用预算")
