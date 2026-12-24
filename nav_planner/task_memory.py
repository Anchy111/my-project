"""Task-local memory and lifecycle. No file, network or UI access."""
from copy import deepcopy
from dataclasses import dataclass, field

from nav_replay.events import redact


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
                  "observation":1, "decision":1, "conflict":1, "correction":1}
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
    "task.completed": ({"accepted"}, "closed"),
}

# Only these payload fields become reusable short-term facts.
FIELDS = {
    "task.started": ("goal", ("goal",)),
    "instruction.validated": ("instruction", ("instruction",)),
    "navigation.started": ("execution", ("instruction","status")),
    "navigation.completed": ("navigation", ("status","simulation")),
    "robot.stopped": ("stop", ("confirmed","simulation","marker")),
    "evidence.received": ("observation", ("frame_id","motion","recent_motion")),
    "verifier.completed": ("model_observation", ("result",)),
    "planner.completed": ("correction", ("result",)),
    "initial.completed": ("plan", ("result",)),
    "verification.conflict": ("conflict", ("reason","change")),
    "verification.decided": ("decision", ("frame_id","verdict","model_verdict","reason","observed")),
    "task.completed": ("outcome", ("status",)),
    "task.state_changed": ("outcome", ("status",)),
    "system.error": ("failure", ("error",)),
}


class TaskManager:
    def __init__(self, task_id):
        self.memory = TaskMemory(task_id)
        self.state = "new"
        self.operation = None
        self.operations = set()
        self.pending = None
        self.frame = 0
        self.assessments = 0
        self.last_sequence = 0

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
            expected = {"insufficient":"supplement","unresolved":"correct","blocked":"blocked"}
            if self.state != expected.get(payload["status"]):
                raise ValueError("任务结束状态不一致")
            self.state = "closed"
        else:
            allowed, next_state = TRANSITIONS[kind]
            if self.state not in allowed:
                raise ValueError(f"状态 {self.state} 不允许 {kind}")
            if kind == "navigation.requested":
                if not operation or operation in self.operations or len(self.operations) >= 2:
                    raise ValueError("重复操作或超过一次重试")
                self.operations.add(operation)
                self.operation = operation
            elif self.operation != operation:
                raise ValueError("过期的操作反馈")
            if kind in ("initial.requested","planner.requested","verifier.requested"):
                if self.pending or not correlation:
                    raise ValueError("重复或缺失模型请求编号")
                self.pending = correlation
            if kind in ("initial.completed","planner.completed","verifier.completed"):
                if not self.pending or correlation != self.pending:
                    raise ValueError("过期的模型响应")
                self.pending = None
            if kind == "evidence.received":
                if payload["frame_id"] <= self.frame or self.assessments >= 2:
                    raise ValueError("过期证据或超过两次验收")
                self.frame = payload["frame_id"]
                self.assessments += 1
            if kind == "verification.decided":
                if payload["frame_id"] != self.frame:
                    raise ValueError("验收与当前证据不符")
                next_state = {"ARRIVED":"accepted", "NEED_EVIDENCE":"supplement",
                              "TOO_FAR":"correct", "WRONG_TARGET":"correct"}[payload["verdict"]]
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
