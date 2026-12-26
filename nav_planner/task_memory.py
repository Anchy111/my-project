"""Task-local memory and lifecycle. No file, network or UI access."""
from copy import deepcopy
from dataclasses import dataclass, field

from nav_replay.events import redact
from .traj5 import STOP_THRESHOLD


@dataclass
class TaskMemory:
    task_id: str
    entries: list = field(default_factory=list)

    def save(self, kind, data, *, source, seq, round_id, operation):
        item = dict(id=f"M{len(self.entries)+1:02d}", kind=kind, source=source, event=seq,
                    round=round_id, operation=operation, data=redact(deepcopy(data)))
        self.entries.append(item)
        return deepcopy(item)

    def select(self, phase):
        # A task has at most two attempts. Never feed raw model replies back as facts.
        limits = {"goal":1, "instruction":2, "navigation":2, "stop":1,
                  "observation":1, "decision":1, "conflict":1, "correction":1, "travel":2}
        if phase == "initial":
            limits = {"goal":1}
        selected = []
        for entry in reversed(self.entries):
            kind = entry["kind"]
            if limits.get(kind, 0):
                limits[kind] -= 1
                selected.append({k:deepcopy(entry[k]) for k in ("id","kind","source","round","data")})
        return selected[::-1]


TRANSITIONS = {
    "task.started": ({"new"}, "planning"),
    "initial.requested": ({"planning"}, "planning"),
    "initial.completed": ({"planning"}, "planned"),
    "instruction.validated": ({"planned","replanned"}, "ready"),
    "navigation.requested": ({"ready"}, "starting"),
    "navigation.started": ({"starting"}, "running"),
    "navigation.prediction": ({"running"}, "running"),
    "s2.requested": ({"running"}, "walking"),
    "s2.finished": ({"walking"}, "running"),
    "walk.requested": ({"running"}, "walking"),
    "walk.finished": ({"walking"}, "running"),
    "task.cancelled": ({"new","planning","planned","ready","starting","running","walking","waiting_stop","stopped","evidence","verifying","evaluating","decided","correct","replanning","replanned","turning","accepted","supplement","held"}, "closed"),
    "shadow.prediction": ({"running"}, "running"),
    "shadow.ended": ({"running"}, "closed"),
    "navigation.completed": ({"running"}, "waiting_stop"),
    "robot.stopped": ({"waiting_stop"}, "stopped"),
    "robot.stop_unconfirmed": ({"waiting_stop"}, "blocked"),
    "evidence.requested": ({"supplement"}, "stopped"),
    "evidence.received": ({"stopped"}, "evidence"),
    "verifier.requested": ({"evidence"}, "verifying"),
    "verifier.completed": ({"verifying"}, "evaluating"),
    "verification.conflict": ({"evaluating"}, "evaluating"),
    "verification.decided": ({"evaluating"}, "decided"),
    "planner.requested": ({"correct"}, "replanning"),
    "planner.completed": ({"replanning"}, "replanned"),
    "motion.requested": ({"replanned"}, "adjusting"),
    "motion.completed": ({"adjusting"}, "waiting_motion_stop"),
    "motion.stopped": ({"waiting_motion_stop"}, "awaiting_observation"),
    "turn.requested": ({"replanned"}, "turning"),
    "turn.confirmed": ({"turning"}, "stopped"),
    "correction.held": ({"replanned"}, "held"),
    "task.completed": ({"accepted"}, "closed"),
}

# Only these payload fields become reusable short-term facts.
FIELDS = {
    "task.started": ("goal", ("goal",)),
    "instruction.validated": ("instruction", ("instruction",)),
    "navigation.started": ("execution", ("instruction","status")),
    "navigation.prediction": ("prediction", ("frame_id","stop_prob","mode","stop_candidate","reset")),
    "shadow.prediction": ("prediction", ("frame_id","pose","stop_prob","waypoints","mode","stop_candidate")),
    "shadow.ended": ("inference_end", ("reason","frames","motion_sent")),
    "navigation.completed": ("navigation", ("status","simulation")),
    "s2.finished": ("travel", ("delta","stamp","frame_id")),
    "walk.finished": ("travel", ("delta","stamp","frame_id")),
    "task.cancelled": ("outcome", ("status","reason")),
    "robot.stopped": ("stop", ("confirmed","simulation","marker")),
    "evidence.received": ("observation", ("frame_id","motion","recent_motion")),
    "verifier.completed": ("model_observation", ("result",)),
    "planner.completed": ("correction", ("result",)),
    "motion.completed": ("motion", ("result",)),
    "motion.stopped": ("motion_stop", ("simulation","new_observation")),
    "turn.confirmed": ("stop", ("stamp","delta","angle_deg","confirmed")),
    "initial.completed": ("plan", ("result",)),
    "verification.conflict": ("conflict", ("reason","change")),
    "verification.decided": ("decision", ("frame_id","verdict","model_verdict","reason","observed")),
    "task.completed": ("outcome", ("status",)),
    "task.state_changed": ("outcome", ("status",)),
    "system.error": ("failure", ("error",)),
}


class TaskManager:
    def __init__(self, task_id, *, live_angles=(), walk_budget=0, allow_s2=False):
        self.memory = TaskMemory(task_id)
        self.state = "new"
        self.operation = None
        self.operations = set()
        self.pending = None
        self.frame = 0
        self.assessments = 0
        self.last_sequence = 0
        self.live_angles = tuple(live_angles)
        self.after_turn = None
        if not 0<=walk_budget<=.6:
            raise ValueError("导航预算无效")
        self.remaining=walk_budget
        self.walked_ops=set()
        self.prediction=None
        self.allow_s2=allow_s2
        self.s2_frame=0

    def apply(self, task_id, kind, payload, *, seq, source, round_id, operation, correlation):
        if self.state == "closed" or task_id != self.memory.task_id:
            raise ValueError("任务已结束或编号不符")
        if seq <= self.last_sequence:
            raise ValueError("事件重复或迟到")
        if kind.endswith(".failed"):
            expected = {"initial.failed":"planning","verifier.failed":"verifying","planner.failed":"replanning"}
            if (self.state != expected.get(kind) or operation != self.operation or
                    not self.pending or correlation != self.pending):
                raise ValueError("失败反馈与当前请求不符")
        if kind == "system.error" or kind.endswith(".failed"):
            self.state = "blocked"
            self.pending = None
        elif kind == "task.state_changed":
            expected = {"insufficient":"supplement","unresolved":"correct","blocked":"blocked",
                        "awaiting_observation":"awaiting_observation","held":"held","stopped":"awaiting_observation"}
            if self.state != expected.get(payload["status"]):
                raise ValueError("任务结束状态不一致")
            self.state = "closed"
        else:
            allowed, next_state = TRANSITIONS[kind]
            if self.state not in allowed:
                raise ValueError(f"状态 {self.state} 不允许 {kind}")
            if kind == "turn.requested":
                if (len(self.operations)!=1 or not operation or operation in self.operations or
                        self.assessments!=1 or self.operation!=payload["parent_operation"] or
                        self.frame!=payload["frame_id"] or payload["angle_deg"] not in (-15,15) or
                        payload["angle_deg"] not in self.live_angles):
                    raise ValueError("真机动作未授权、重复或依据过期")
                self.operations.add(operation)
                self.operation=operation
            elif kind == "motion.requested":
                if (not operation or operation in self.operations or len(self.operations)!=1 or
                        payload.get("parent_operation")!=self.operation or
                        payload["frame_id"]!=self.frame or payload.get("simulation") is not True):
                    raise ValueError("模拟微调请求与当前任务或验收帧不一致")
                self.operations.add(operation)
                self.operation = operation
            elif kind == "navigation.requested":
                if not operation or operation in self.operations or len(self.operations) >= 2:
                    raise ValueError("重复操作或超过一次重试")
                self.operations.add(operation)
                self.operation = operation
            elif self.operation != operation and kind!="task.cancelled":
                raise ValueError("过期的操作反馈")
            if kind=="turn.confirmed":
                if payload["confirmed"] is not True or not payload["stamp"]>0:
                    raise ValueError("停稳未确认")
                self.after_turn=payload["stamp"]
            if kind=="navigation.prediction":
                self.prediction=(operation,payload.get("frame_id"),payload.get("stop_prob"))
            if kind=="s2.requested":
                frame=payload["frame_id"]
                if (not self.allow_s2 or not self.prediction or self.prediction[:2]!=(operation,frame)
                        or not 0 <= self.prediction[2] <= STOP_THRESHOLD or frame<=self.s2_frame):
                    raise ValueError("S2 操作未授权或预测无效")
                self.s2_frame=frame
            if kind=="s2.finished":
                if not payload["camera_stamp"]>payload["stamp"]>0 or payload["frame_id"]<=self.s2_frame:
                    raise ValueError("S2 缺少停稳后照片")
                self.after_turn=payload["stamp"]
            if kind=="walk.requested":
                distance=payload["distance"]
                if (operation in self.walked_ops or not operation or not .12<=distance<=min(.30,self.remaining)
                        or not self.prediction or self.prediction[:2]!=(operation,payload["frame_id"])
                        or not 0 <= self.prediction[2] <= STOP_THRESHOLD or not abs(payload["bearing"])<=12):
                    raise ValueError("过期、重复、超范围或停止建议后的行走请求")
                self.walked_ops.add(operation)
                self.remaining-=distance
                self.requested_distance=distance
            if kind=="walk.finished":
                if payload["settled"] is not True or not payload["camera_stamp"]>payload["stamp"]>0:
                    raise ValueError("缺少行走停稳后照片")
                self.after_turn=payload["stamp"]
                self.remaining-=max(0,payload["measured"]-self.requested_distance)
            if kind == "motion.completed":
                result = payload["result"]
                if (result.get("operation_id")!=operation or result.get("simulation") is not True or
                        result.get("motion_sent") is not False or result.get("new_observation") is not False):
                    raise ValueError("模拟微调回执无效")
            if kind == "motion.stopped" and (payload.get("simulation") is not True or
                                              payload.get("new_observation") is not False):
                raise ValueError("模拟停稳不能代替新观测")
            if kind in ("initial.requested","planner.requested","verifier.requested"):
                if self.pending or not correlation:
                    raise ValueError("重复或缺失模型请求编号")
                self.pending = correlation
            if kind in ("initial.completed","planner.completed","verifier.completed"):
                if not self.pending or correlation != self.pending:
                    raise ValueError("过期的模型响应")
                self.pending = None
            if kind == "evidence.received":
                if self.after_turn is not None and not payload["camera_stamp"]>self.after_turn:
                    raise ValueError("复验照片早于停稳")
                if payload["frame_id"] <= self.frame or self.assessments >= 2:
                    raise ValueError("过期证据或超过两次验收")
                self.frame = payload["frame_id"]
                self.assessments += 1
            if kind == "verification.decided":
                if payload["frame_id"] != self.frame:
                    raise ValueError("验收与当前证据不符")
                next_state = {"ARRIVED":"accepted", "NEED_EVIDENCE":"supplement",
                              "TOO_FAR":"correct", "WRONG_TARGET":"correct","MISALIGNED":"correct"}[payload["verdict"]]
            self.state = next_state
        self.last_sequence = seq
        if kind in FIELDS:
            category, fields = FIELDS[kind]
            data = {k:payload[k] for k in fields if k in payload}
            if kind == "robot.stopped":
                data["confirmed"] = True
            return self.memory.save(category, data, source=source, seq=seq,
                                    round_id=round_id, operation=operation)

    def context(self, phase):
        return dict(state=self.state, navigation_round=len(self.operations),
                    simulation=True, records=self.memory.select(phase))
