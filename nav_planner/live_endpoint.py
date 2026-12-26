"""One live endpoint decision, with a single bounded correction budget."""

import argparse
import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
from threading import Event
from uuid import uuid4

from nav_replay.events import Recording
from nav_replay.preview import start, stream_publisher
from nav_replay.report import export
from nav_replay.sources import ROOT
from .go2_adapter import session, Walk, S2Goal
from .motion_tools import Limits
from .qwen import Qwen, ModelError
from .recovery import route, specs
from .task_memory import TaskManager
from .tools import door_instruction, unique
from .traj5 import Traj5, exchange, stamp
from .visual_endpoint import visual_decision

CONFIG = ROOT / "versions/v0.6.1"
LIMITS = Limits(15, 0.01)


def config(name):
    return json.loads((CONFIG / (name + ".json")).read_text(encoding="utf8"))


def available(angles):
    restart, turn, _, hold = specs(LIMITS)
    hold["function"]["description"] = "暂缓纠错，保持静止，不发送运动指令"
    if not angles:
        return [restart, hold]
    turn["function"]["description"] = "真实 Go2 原地转一次，左正右负，单位度"
    turn["function"]["parameters"]["properties"]["angle_deg"] = dict(type="integer", enum=list(angles))
    return [restart, turn, hold]


def select(reply, previous, angles):
    if not reply.calls:
        return "hold", None
    if len(reply.calls) != 1:
        raise ValueError("拒绝一次请求多个动作")
    call = reply.calls[0]
    if call.name == "restart_navigation":
        return "restart", route(call, previous)
    command = LIMITS.parse(call)
    if command.name == "stop_motion":
        return "hold", None
    if (
        command.name != "turn_relative"
        or command.amount not in angles
        or command.amount not in (-15, 15)
    ):
        raise ValueError("未授权的真机动作")
    return "turn", command


def verdict(result, frame, alignment=False):
    conclusion = visual_decision(result, frame, "single")
    facing = result.get("facing")
    if facing not in ("CENTER", "LEFT", "RIGHT", "UNKNOWN"):
        raise ValueError("缺少门的相对方向")
    if alignment:
        if (
            result["identity"] != "MATCH"
            or not result["outside"]
            or result["leaves"] != "ONE"
            or result["brown_wood"] != "YES"
            or result["glass_strip"] != "YES"
        ):
            return "NEED_EVIDENCE"
        if facing in ("LEFT", "RIGHT") and result.get("alignment") == "MISALIGNED":
            return "MISALIGNED"
        if facing == "CENTER" and result.get("alignment") == "ALIGNED":
            return "ARRIVED"
        return "NEED_EVIDENCE"
    if conclusion == "ARRIVED" and facing != "CENTER":
        return "NEED_EVIDENCE" if facing == "UNKNOWN" else "MISALIGNED"
    return conclusion


class LiveEndpoint:
    event_mode = "live_endpoint"

    def recovery_tools(self):
        return available(self.angles)

    def __init__(self, folder, client, vln, expected, dispatch, angles, publish, alignment=False):
        self.folder, self.client, self.vln = folder, client, vln
        self.expected, self.dispatch, self.angles = expected, dispatch, angles
        self.publish = publish
        self.cfg = config("live_endpoint")
        self.alignment = alignment
        if alignment:
            self.cfg["goal"] = self.cfg["alignment_goal"]
            self.cfg["verify_extra"] += "\n" + self.cfg["alignment_check"]
        self.run = Recording(folder.name)
        self.manager = TaskManager(folder.name, live_angles=angles)
        self.op = None
        self.round = 1
        self.corr = uuid4().hex
        self.frames = []
        self.previous = None
        self.tool = None

    def emit(self, source, kind, data, *, track=False):
        links = dict(
            task_id=self.run.run_id, operation_id=self.op, round_id=self.round, correlation_id=self.corr
        )
        if track:
            saved = self.manager.apply(
                self.run.run_id,
                kind,
                data,
                seq=len(self.run.events) + 1,
                source=source,
                round_id=self.round,
                operation=self.op,
                correlation=self.corr,
            )
        self.run.emit(
            source,
            kind,
            data,
            mode=self.event_mode,
            stamp=datetime.now(timezone.utc).isoformat(),
            **links,
        )
        with (self.folder / "events.jsonl").open("a", encoding="utf8") as f:
            print(json.dumps(self.run.events[-1], ensure_ascii=False), file=f)
        self.publish(self.run)
        print(kind, flush=True)
        if track and saved:
            self.emit("memory", "memory.saved", dict(item=saved))

    def step(self, kind, source="manager", **data):
        self.emit(source, kind, data, track=True)

    def sample(self, purpose, command=None, baseline=None):
        sequence = ["service.ready", "evidence.received"]
        if command:
            if isinstance(command, S2Goal):
                sequence += ["s2.selected", "motion.reserve", "motion.started", "s2.accepted",
                             "s2.stopped", "motion.settled"]
            else:
                sequence += ["motion.reserve", "motion.started", "motion.zero", "motion.settled"]
        sequence += ["evidence.received", "service.finished"]
        pair = []
        replies = {}
        self.emit("pc", "capture.requested", dict(purpose=purpose))

        def receive(kind, p):
            if kind in ("s2.progress", "lidar.checked", "walk.progress", "motion.interrupted"):
                self.emit("go2", kind, p)
                replies[kind] = p
                return
            if kind == "service.failed":
                self.emit("go2", kind, p)
                raise ValueError("狗端拒绝或反馈中断 · " + str(p.get("reason", "")))
            if not sequence or sequence.pop(0) != kind:
                raise ValueError("狗端回执顺序错误")
            if kind == "evidence.received":
                raw = base64.b64decode(p.pop("jpeg"), validate=True)
                if (
                    p["frame_id"] != len(pair) + 1
                    or not p["pose"]
                    or p["reference"] != ["odom", "base_link"]
                    or (self.frames and p["camera_stamp"] <= self.frames[-1]["camera_stamp"])
                ):
                    raise ValueError("照片过期或坐标系不一致")
                i = len(self.frames) + 1
                p.update(frame_id=i, sha256=hashlib.sha256(raw).hexdigest(), purpose=purpose)
                self.run.image(i, raw, p["sha256"])
                (self.folder / f"{i}.jpg").write_bytes(raw)
                self.frames.append(p)
                pair.append(p)
                self.emit("go2", "camera.received", p)
                return
            self.emit("go2", kind, p)
            replies[kind] = p

        self.dispatch(command, receive, baseline)
        if sequence:
            raise ValueError("缺少狗端回执")
        end = replies["service.finished"]
        if "remote_override" in end["violations"]:
            raise ValueError("检测到遥控接管，当前操作已中止")
        if (
            not abs(end["yaw_rate"]) < 0.06
            or not end["speed"] < 0.04
            or not end["remote_idle"]
            or end["error_code"] != 100
            or end["violations"]
        ):
            raise ValueError("未确认自由行走状态下静止")
        if command:
            marker = replies["motion.settled"]["stamp"]
            if not pair[0]["camera_stamp"] < marker < pair[1]["camera_stamp"]:
                raise ValueError("缺少停稳后的新照片")
            if isinstance(command, Walk):
                started = replies["motion.started"]
                if (
                    started["target_m"] != command.distance
                    or started["bearing_deg"] != command.bearing
                    or not replies["lidar.checked"]["clear"]
                ):
                    raise ValueError("导航段与指令不一致")
            elif isinstance(command, S2Goal):
                if (replies["s2.accepted"]["mode"] != "PLANNER" or replies["s2.stopped"]["mode"] != "STOP"
                        or replies["s2.selected"]["world"] != replies["motion.started"]["target_world"]):
                    raise ValueError("S2 回执不符")
            elif replies["motion.started"]["target_deg"] != command.amount:
                raise ValueError("动作回执与请求不一致")
        else:
            d = end["delta"]
            if not (abs(d["turn"]) < 1 and math.hypot(d["forward"], d["left"]) < 0.02):
                raise ValueError("取证期间位姿不稳定")
        return pair, replies

    def navigate(self, text):
        self.step("instruction.validated", instruction=text)
        self.op, self.corr = uuid4().hex, uuid4().hex
        self.step("navigation.requested", instruction=text, motion_sent=False)
        cfg = self.vln.begin(text, expected=self.expected)
        self.step("navigation.started", "traj5", instruction=text, status="inference_only", config=cfg)
        for _ in range(self.cfg["max_pairs"]):
            pair, _ = self.sample("VLN 输入")
            for frame in pair:
                i = frame["frame_id"]
                self.corr = uuid4().hex
                self.emit("pc", "navigation.input", dict(frame_id=i, instruction=text))
                prediction = self.vln.step(base64.b64decode(self.run.images[i].split(",")[1]))
                self.expected = prediction["ts"]
                self.step("navigation.prediction", "traj5", frame_id=i, **prediction)
                if prediction["stop_candidate"]:
                    self.step(
                        "navigation.completed",
                        "traj5",
                        status="stop_candidate",
                        simulation=False,
                        motion_sent=False,
                        frame_id=i,
                    )
                    pair, receipt = self.sample("停稳核验")
                    self.step(
                        "robot.stopped",
                        "go2",
                        simulation=False,
                        marker=pair[0]["frame_id"],
                        delta=receipt["service.finished"]["delta"],
                    )
                    return pair[-1]
        raise ValueError("真实 VLN 未连续建议停止，未触发验收或运动")

    def ask(self, phase, rows, extra, tools=None):
        self.corr = uuid4().hex
        packet = dict(
            goal=self.cfg["goal"],
            memory=self.manager.memory.select(phase),
            observations=[
                dict(frame_id=r["frame_id"], pose=r["pose"], camera_stamp=r["camera_stamp"])
                for r in rows
            ],
            latest_frame=rows[-1]["frame_id"],
        )
        content = [dict(type="text", text=json.dumps(packet, ensure_ascii=False))]
        for r in rows:
            content.append(dict(type="image_url", image_url=dict(url=self.run.images[r["frame_id"]])))
        messages = [
            dict(role="system", content=self.cfg["context"] + "\n" + extra),
            dict(role="user", content=content),
        ]

        def audit(body):
            data = deepcopy(body)
            for item, r in zip(data["messages"][1]["content"][1:], rows):
                item["image_url"] = dict(frame_id=r["frame_id"], sha256=r["sha256"])
            self.step(phase + ".requested", "pc", body=data)

        reply = self.client.chat(messages, tools=tools, structured=not tools, before_send=audit)
        if not tools and reply.calls:
            raise ValueError("验收阶段拒绝工具调用")
        result = reply.message() if tools else json.loads(reply.text, object_pairs_hook=unique)
        self.step(phase + ".completed", self.client.source, result=result, usage=reply.usage)
        return reply if tools else result

    def verify(self, row, delta=None):
        i = row["frame_id"]
        self.step("evidence.received", "go2", frame_id=i, camera_stamp=row["camera_stamp"], motion=delta)
        rows = [self.previous, row] if self.previous else [row]
        fields = self.cfg["fields"]
        if self.alignment:
            fields = fields[:-1] + ',"alignment":"<ALIGNED/MISALIGNED/UNKNOWN>"}'
        answer = self.ask(
            "verifier",
            rows,
            self.cfg["verify"]
            + "\n"
            + self.cfg["verify_extra"]
            + "\n以下顶层字段必须全部返回，不得省略或改名，包括 approach。\n"
            + fields,
        )
        decision = verdict(answer, i, self.alignment)
        self.step(
            "verification.decided",
            frame_id=i,
            verdict=decision,
            model_verdict=answer["verdict"],
            reason=answer["reason"],
            observed=answer["facing"],
            proximity=answer["proximity"],
            alignment=answer.get("alignment"),
        )
        self.previous = row
        return decision

    def correct(self, text):
        row = self.previous
        reply = self.ask("planner", [self.frames[0], row], self.cfg["choose"], self.recovery_tools())
        for call in reply.calls:
            self.emit(
                self.client.source,
                "tool.requested",
                dict(name=call.name, arguments=call.arguments, tool_call_id=call.id),
            )
        kind, action = select(reply, text, self.angles)
        if not reply.calls:
            self.step("correction.held", reason=reply.text)
            return "held"
        call = reply.calls[0]
        self.tool = dict(name=call.name, tool_call_id=call.id)
        self.emit("manager", "tool.started", self.tool)
        if kind == "hold":
            self.step("correction.held", reason=call.arguments)
            self.receipt(dict(status="held"))
            return "held"
        self.round = 2
        if kind == "restart":
            self.emit(
                "manager", "correction.checked", dict(previous=text, instruction=action, passed=True)
            )
            after = self.navigate(action)
            self.receipt(
                dict(
                    getattr(self, "nav_receipt", dict(status="stop_candidate", motion_sent=False)),
                    instruction=action,
                )
            )
            return self.verify(after)
        parent = self.op
        self.op = uuid4().hex
        self.step(
            "turn.requested",
            parent_operation=parent,
            angle_deg=action.amount,
            frame_id=row["frame_id"],
            **self.tool,
        )
        pair, events = self.sample("真机微调", action, row)
        delta = events["service.finished"]["delta"]
        self.step(
            "turn.confirmed",
            "go2",
            confirmed=True,
            stamp=events["motion.settled"]["stamp"],
            angle_deg=action.amount,
            delta=delta,
        )
        self.receipt(dict(status="settled", delta=delta, frame_id=pair[-1]["frame_id"]))
        return self.verify(pair[-1], delta)

    def receipt(self, result):
        self.emit("manager", "tool.completed", dict(**self.tool, result=result))
        self.tool = None

    def play(self):
        try:
            self.step(
                "task.started", goal=self.cfg["goal"], angles=self.angles, alignment_only=self.alignment
            )
            self.step("initial.requested", source="pc", policy="fixed_goal")
            text = door_instruction(self.cfg["instruction"])
            self.step("initial.completed", result=dict(instruction=text))
            result = self.verify(self.navigate(text))
            if self.manager.state == "correct":
                result = self.correct(text)
            if result == "ARRIVED":
                self.step("task.completed", status="accepted")
            else:
                status = {"supplement": "insufficient", "held": "held", "correct": "unresolved"}[
                    self.manager.state
                ]
                self.step("task.state_changed", status=status, verdict=result)
        except Exception as exc:
            if getattr(self, "cancel", None) and self.cancel.is_set():
                self.step("task.cancelled", status="cancelled", reason="操作者取消，未承诺停稳")
                return False
            error = str(exc) if isinstance(exc, (ValueError, ModelError)) else type(exc).__name__
            if self.tool:
                self.emit("manager", "tool.failed", dict(**self.tool, error=error))
            self.step("system.error", error=error)
            self.step("task.state_changed", status="blocked")
            return False
        return True


def main():
    p = argparse.ArgumentParser()
    for flag in ("online", "exclusive", "allow-upload"):
        p.add_argument("--" + flag, required=True, action="store_true")
    p.add_argument("--device", type=Path, required=True)
    p.add_argument("--expected-ts", required=True)
    p.add_argument("--allow-turn", action="store_true")
    p.add_argument("--alignment-only", action="store_true")
    p.add_argument("--port", type=int, default=5843)
    args = p.parse_args()
    expected = None if args.expected_ts == "empty" else float(args.expected_ts)
    if stamp(exchange("/frame")) != expected:
        p.error("VLN 缓存已变化")
    folder = ROOT / "runs/v0.6.1" / uuid4().hex[:12]
    folder.mkdir(parents=True)
    print(folder, flush=True)
    api = config("planner")
    server = start(args.port)
    publish = stream_publisher(server, "live_endpoint.html")
    with session(args.device) as dispatch:
        task = LiveEndpoint(
            folder,
            Qwen(api["model"], api["timeout"]),
            Traj5(),
            expected,
            dispatch,
            (-15, 15) if args.allow_turn else (),
            publish,
            args.alignment_only,
        )
        task.play()
    print(export({"live_endpoint": task.run}, folder=folder), flush=True)
    Event().wait()


if __name__ == "__main__":
    main()
