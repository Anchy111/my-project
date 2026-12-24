"""Allowlisted tool definitions and per-run state."""
from dataclasses import asdict
import json
import re
from uuid import uuid4

from nav_replay.events import SECRET
from nav_replay.motion import estimate


def schema(name, description, **fields):
    properties = {k: dict(type="string", minLength=1, maxLength=size) for k, size in fields.items()}
    params = dict(type="object", properties=properties, required=list(fields), additionalProperties=False)
    return dict(type="function", function=dict(name=name, description=description, parameters=params))


TOOLS = [
    schema("get_latest_frame", "获取当前回放游标处的实拍图，图片随下一条用户消息提供"),
    schema("get_motion_summary", "获取游标前后两张（上一帧至当前帧）的里程计估算，米和度，前左为正"),
    schema("get_history", "读取本次会话最近十条模型笔记以及模拟导航状态"),
    schema("write_log", "添加本次会话的模型笔记，不代表传感器事实", text=500),
    schema("start_vln", "仅启动模拟导航。instruction 为简短英文动作句，例如 turn right, go to the blue chair", instruction=200),
    schema("stop_vln", "取消指定模拟导航。operation_id 必须使用 start_vln 返回值", operation_id=64),
]
SPECS = {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS}


def unique(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("参数重复")
    return dict(pairs)


def arguments(call):
    if call.name not in SPECS:
        raise ValueError("未注册工具")
    try:
        args = json.loads(call.arguments, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise ValueError("参数 JSON 无效") from None
    fields = SPECS[call.name]["properties"]
    if not isinstance(args, dict) or args.keys() != fields.keys():
        raise ValueError("参数缺失或包含多余字段")
    for name, value in args.items():
        if (not isinstance(value, str) or not value.strip() or len(value) > fields[name]["maxLength"]
                or SECRET.search(value)):
            raise ValueError("参数类型、长度或隐私校验失败")
    return args


def instruction(value):
    # Keep the historical English format guard, without importing a version entry point.
    if not value.isascii() or not value.isprintable():
        raise ValueError("VLN 指令应为单行英文")
    text = re.sub(r"([.,])(?=[A-Za-z])", r"\1 ", " ".join(value.split()))
    plain = re.sub(r'"[A-Za-z0-9][A-Za-z0-9 \x27-]*"', "label", text)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 '-]*(?:[.,] [A-Za-z][A-Za-z0-9 '-]*)*\.?", plain):
        raise ValueError("VLN 指令格式无效")
    return text


DOOR_ROUTE = re.compile(
    r"(?:(?:turn|bear) (?:left|right)(?: slightly)?, )?"
    r"(?:approach|go to|move forward to|walk to) the brown wooden door,? "
    r"and stop (?:before entering it|in front of it without entering|outside it without entering)\.?",
    re.IGNORECASE | re.ASCII)


def door_instruction(text):
    """Closed grammar for the brown-door exercise only."""
    text = instruction(text)
    if not DOOR_ROUTE.fullmatch(text):
        raise ValueError("目标约束不符。须明确棕色木门及进门前停止，禁止附加动作")
    return text


class SimulatedVLN:
    active = None

    def start(self, text, emit):
        if self.active:
            raise ValueError("已有模拟导航在运行")
        operation = uuid4().hex
        emit("navigation.requested", dict(instruction=text), operation)
        self.active = operation
        emit("navigation.started", dict(status="running", instruction=text), operation)
        return dict(operation_id=operation, status="running", simulation=True)

    def cancel(self, operation, emit):
        if not self.active or self.active != operation:
            raise ValueError("模拟导航编号过期或不存在")
        self.active = None
        emit("navigation.cancelled", dict(status="cancelled"), operation)
        return dict(operation_id=operation, status="cancelled", simulation=True)

    def complete(self, operation, emit):
        if not self.active or self.active != operation:
            raise ValueError("非当前模拟导航的结束反馈")
        self.active = None
        emit("navigation.completed", dict(status="ended", simulation=True), operation)


class Tools:
    def __init__(self, archive=None, frame=None, validate=instruction):
        self.validate = validate
        self.vln = SimulatedVLN()
        self.notes = []
        self.archive = archive
        self.rows = {}
        if archive is not None:
            self.rows = {e["payload"]["frame_id"]: e["payload"] for e in archive.events}
            if frame is None:
                frame = max(self.rows)
            if frame not in self.rows or frame not in archive.images:
                raise ValueError("指定帧不在同步归档中")
        self.frame = frame

    def execute(self, name, args, emit):
        if name == "start_vln":
            return self.vln.start(self.validate(args["instruction"]), emit)
        if name == "stop_vln":
            return self.vln.cancel(args["operation_id"], emit)
        if name == "write_log":
            self.notes.append(args["text"])
            return dict(note_id=len(self.notes), source="model")
        if name == "get_history":
            return dict(model_notes=self.notes[-10:], active_operation=self.vln.active)
        i = self.frame
        if i not in self.rows:
            raise ValueError("没有接入同步归档")
        if name == "get_latest_frame":
            return dict(frame_id=i, camera_stamp=self.rows[i]["camera_stamp"], archive=self.archive.run_id)
        if name == "get_motion_summary":
            if i-1 not in self.rows:
                raise ValueError("缺少上一帧")
            return dict(frames=[i-1, i], archive=self.archive.run_id,
                        **asdict(estimate([self.rows[i-1], self.rows[i]])))
        raise ValueError("未注册工具")
