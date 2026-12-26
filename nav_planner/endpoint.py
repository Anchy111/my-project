"""Post-stop verification only. Evidence is historical, all actuation is simulated."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
import time
from uuid import uuid4

from nav_replay.events import Recording
from nav_replay.motion import estimate
from .qwen import ModelError
from .tools import SimulatedVLN, door_instruction, instruction, unique


TARGETS = {
    "single": ("到达参考图中带竖条玻璃的棕色单扇木门前的参考停点，不要进门。",
               "the brown wooden door"),
    "double": ("找到棕色双扇木门，两扇各有一个银色拉手，停在门外，不要进门。",
               "the brown wooden double door with two silver handles"),
}
VERDICTS = {"ARRIVED", "WRONG_TARGET", "TOO_FAR", "NEED_EVIDENCE"}


def routes(target):
    noun = TARGETS[target][1]
    verbs = ("go to", "move forward to", "approach") if target == "single" else ("go to", "find", "locate")
    return [f"{v} {noun} and stop before entering it" for v in verbs]


def checked_route(target, text, previous):
    normalized = instruction(text).lower().removesuffix(".")
    if normalized not in routes(target) or normalized == previous:
        raise ValueError("目标、门外停止约束或纠错指令不符合要求")
    return door_instruction(normalized) if target == "single" else normalized


@dataclass(frozen=True)
class Stop:
    operation: str
    stamp: float
    confirmed: bool


def fresh_motion(rows, frame, stop, current, previous):
    if not stop.confirmed or not current or stop.operation != current:
        raise ValueError("停稳未确认或操作编号过期")
    if frame <= previous or rows[frame]["camera_stamp"] <= stop.stamp:
        raise ValueError("缺少停稳之后的新证据")
    motion = estimate([rows[frame-1], rows[frame]])
    if motion.motion != "STILL" or abs(motion.yaw_change_deg) > 3:
        raise ValueError("取证期间位姿不稳定")
    return motion


def validate_answer(answer, frame):
    if (not isinstance(answer, dict) or type(answer.get("frame_id")) is not int
            or answer["frame_id"] != frame or answer.get("verdict") not in VERDICTS
            or type(answer.get("outside")) is not bool or not isinstance(answer.get("reason"), str)
            or not answer["reason"].strip()):
        raise ValueError("验收回复字段不完整或引用了错误帧")


def decision(answer, frame, distance, tolerance):
    validate_answer(answer, frame)
    verdict = answer["verdict"]
    if verdict == "ARRIVED":
        if not answer["outside"]:
            return "NEED_EVIDENCE"
        if distance is not None and distance > tolerance:
            return "TOO_FAR"
    if verdict == "TOO_FAR" and (distance is None or distance <= tolerance):
        return "NEED_EVIDENCE"
    return verdict


@dataclass(frozen=True)
class EndCorrection:
    status: str


class Endpoint:
    mode = "reference"
    event_mode = "simulation"

    def goal(self, target):
        return TARGETS[target][0]

    def __init__(self, client, archive, journal, cfg, publish=None):
        self.client, self.archive, self.cfg = client, archive, cfg
        self.journal, self.publish = journal, publish
        self.rows = {e["payload"]["frame_id"]:e["payload"] for e in archive.events}
        self.run = Recording("endpoint-" + uuid4().hex)
        self.vln = SimulatedVLN()
        self.task = self.operation = self.correlation = None
        self.round = None
        self.prior = {}

    def emit(self, source, kind, payload, operation=None):
        self.run.emit(source, kind, payload, mode=self.event_mode, stamp=datetime.now(timezone.utc).isoformat(),
                      task_id=self.task, round_id=self.round, operation_id=operation or self.operation,
                      correlation_id=self.correlation)
        print(json.dumps(self.run.events[-1], ensure_ascii=False), file=self.journal, flush=True)
        if self.publish:
            self.publish(self.run)

    def navigation(self, kind, payload, operation):
        self.emit("mock_vln", kind, payload, operation)

    def simulate(self, frame, text):
        self.round += 1
        self.correlation = f"{self.task}:{self.round}"
        self.operation = self.vln.start(text, self.navigation)["operation_id"]
        self.vln.complete(self.operation, self.navigation)
        # Fixture only. Odometry may veto a simulated acknowledgement, never prove real stopping.
        before, marker = self.rows[frame-2], self.rows[frame-1]
        movement = estimate([before, marker])
        ok = movement.motion == "STILL" and abs(movement.yaw_change_deg) <= 3
        stop = Stop(self.operation, marker["camera_stamp"], ok)
        self.emit("mock_robot", "robot.stopped" if ok else "robot.stop_unconfirmed",
                  dict(simulation=True, marker=frame-1, stamp=stop.stamp, motion=asdict(movement)))
        return stop

    def send(self, messages, phase, images):
        return self.client.chat(messages, structured=True)

    def ask(self, phase, prompt, context, images):
        self.correlation = uuid4().hex
        parts = [dict(type="text", text=json.dumps(context, ensure_ascii=False))]
        for label, i in images:
            parts.extend([dict(type="text", text=f"{label} #{i}"),
                          dict(type="image_url", image_url=dict(url=self.run.images[i]))])
        request = dict(prompt=prompt, context=context, frames=[i for _, i in images])
        self.emit("pc", phase+".requested", request)
        key = json.dumps([phase, request], sort_keys=True, ensure_ascii=False)
        if key in self.prior:
            old = self.prior[key]
            self.emit("qwen_replay", phase+".completed", dict(old["payload"],
                      original_run=old["payload"].get("original_run", old["run_id"]),
                      original_sequence=old["payload"].get("original_sequence", old["sequence"])))
            return old["payload"]["result"]
        start = time.monotonic()
        try:
            reply = self.send([dict(role="system", content=prompt),
                               dict(role="user", content=parts)], phase, images)
            answer = json.loads(reply.text, object_pairs_hook=unique)
            if not isinstance(answer, dict) or reply.calls:
                raise ValueError("预期结构化回复")
        except (ValueError, ModelError) as exc:
            self.emit(self.client.source, phase+".failed", dict(error=str(exc)))
            raise
        self.emit(self.client.source, phase+".completed", dict(result=answer, usage=reply.usage,
                  frames=[i for _, i in images], latency_ms=round((time.monotonic()-start)*1000)))
        return answer

    def verify(self, target, frame, stop, previous, history):
        motion = fresh_motion(self.rows, frame, stop, self.operation, previous)
        row = self.rows[frame]
        images = []
        gap = None
        if target == "single":
            ref = self.cfg["reference"]
            if ref >= frame:
                raise ValueError("参考帧必须早于当前帧")
            offset = estimate([self.rows[i] for i in range(ref, frame+1)])
            gap = round(math.hypot(offset.forward_m, offset.left_m), 4)
            images.append(("参考停点", ref))
        images.append(("当前验收", frame))
        for _, i in images:
            self.run.images[i] = self.archive.images[i]
        context = dict(goal=self.goal(target), frame_id=frame, motion=asdict(motion),
                       offset_from_reference_m=gap, tolerance_m=self.cfg["tolerance_m"] if gap is not None else None,
                       history=history)
        self.emit("archive", "evidence.received", dict(**context, archive=self.archive.run_id,
                  frames=[i for _, i in images], camera_stamp=row["camera_stamp"], pose=row["pose"]))
        result = self.ask("verifier", self.cfg["verify"], context, images)
        verdict = decision(result, frame, gap, self.cfg["tolerance_m"])
        summary = dict(frame_id=frame, verdict=verdict, reason=result["reason"], offset_m=gap)
        self.emit("manager", "verification.decided", summary)
        return summary

    def initial_instruction(self, target, goal):
        return checked_route(target, routes(target)[0], None)

    def alternatives(self, target, current):
        return routes(target)[1:]

    def correction_instruction(self, target, current, summary):
        correction = self.ask("planner", self.cfg["correct"], dict(goal=self.goal(target), previous=current,
                              evidence=summary, allowed=self.alternatives(target,current)), [])
        return checked_route(target, correction.get("instruction"), current)

    def next_observation(self, stop, frame, current, previous):
        if stop is None:
            if self.round >= 2 or frame-1 <= previous:
                raise ValueError("超出重试上限或模拟停稳标记未更新")
            stop = self.simulate(frame, current)
        else:
            self.emit("manager", "evidence.requested", dict(reason="原操作补证，不重启导航"))
        return stop, frame

    def scenario(self, case):
        target = case["target"]
        goal = self.goal(target)
        self.emit("manager", "task.started", dict(goal=goal, label=case["label"]))
        current = self.initial_instruction(target, goal)
        history = []
        stop = None
        previous = 0
        for index, frame in enumerate(case["frames"]):
            stop, frame = self.next_observation(stop, frame, current, previous)
            summary = self.verify(target, frame, stop, previous, history)
            previous = frame
            history.append(summary)
            if summary["verdict"] == "ARRIVED":
                return "accepted"
            if index == len(case["frames"])-1:
                return "insufficient" if summary["verdict"] == "NEED_EVIDENCE" else "unresolved"
            if summary["verdict"] == "NEED_EVIDENCE":
                continue
            current = self.correction_instruction(target, current, summary)
            if isinstance(current, EndCorrection):
                return current.status
            self.emit("manager", "instruction.validated", dict(instruction=current, goal=goal))
            stop = None
        raise ValueError("缺少终点样本")

    def play(self):
        self.emit("pc", "experiment.started", dict(model=self.client.model, supervision=False, assessment=self.mode,
                  archive=self.archive.run_id, cases=[c["label"] for c in self.cfg["cases"]]))
        results = []
        for n, case in enumerate(self.cfg["cases"], 1):
            self.task, self.round = f"{self.run.run_id}-{n}", 0
            self.operation = self.correlation = None
            try:
                status = self.scenario(case)
            except (KeyError, ValueError, TypeError, ModelError) as exc:
                self.emit("manager","system.error",dict(error=str(exc)))
                status = "blocked"
            results.append(status)
            self.emit("manager", "task.completed" if status=="accepted" else "task.state_changed",
                      dict(status=status, label=case["label"]))
        self.task = self.operation = self.round = self.correlation = None
        self.emit("pc", "experiment.finished", dict(results=results))
        return results
