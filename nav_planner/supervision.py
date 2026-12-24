"""One clocked archive stream, one in-flight review and one latest pending window."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
import time

from nav_replay.motion import estimate
from .qwen import ModelError
from .session import Session
from .tools import TOOLS, Tools, door_instruction


def validate_stream(rows):
    if len(rows) < 2:
        raise ValueError("同步帧不足")
    for a, b in zip(rows, rows[1:]):
        estimate([a, b])


def specs(final, active, can_start):
    names = {"write_log"}
    if active:
        names.add("stop_vln")
    elif can_start and not final:
        names.add("start_vln")
    selected = []
    for tool in TOOLS:
        fn = tool["function"]
        if fn["name"] in names:
            if fn["name"] == "start_vln":
                fn = dict(fn, description="按系统指定的棕色木门英文格式启动一次模拟导航")
            selected.append(dict(type="function", function=fn))
    return selected


class Supervisor(Session):
    def __init__(self, client, archive, journal, cfg, publish=None):
        super().__init__(client, Tools(archive, validate=door_instruction), journal, publish=publish)
        self.cfg = cfg
        self.rows = list(self.tools.rows.values())
        validate_stream(self.rows)
        self.starts = 0
        self.last_cancel = -1
        self.feedback = []
        self.pending = None
        self.job = None
        self.blocked = False

    def frame(self, index, elapsed):
        row = self.rows[index]
        i = self.tools.frame = row["frame_id"]
        self.run.images[i] = self.tools.archive.images[i]
        motion = asdict(estimate(self.rows[index-1:index+1])) if index else None
        self.emit("archive", "evidence.received",
                  dict(frame_id=i, archive=self.tools.archive.run_id, camera_stamp=row["camera_stamp"],
                       offset_s=round(row["camera_stamp"]-self.rows[0]["camera_stamp"], 4),
                       elapsed_s=round(elapsed, 4), pose=row["pose"], motion=motion),
                  self.tools.vln.active)
        size = self.cfg["batch_size"]
        if (index+1) % size == 0 or index == len(self.rows)-1:
            if self.pending is not None:
                self.emit("pc", "inspection.skipped", dict(end_frame=self.pending["end"], reason="superseded"))
            self.pending = dict(end=i, index=index, final=index==len(self.rows)-1,
                                due=self.origin+(row["camera_stamp"]-self.rows[0]["camera_stamp"]))

    def submit(self, executor):
        window, self.pending = self.pending, None
        self.window = window
        self.turn += 1
        self.round_id = self.turn
        end = window["index"]
        start = end - end % self.cfg["batch_size"]
        frames = self.rows[start:end+1]
        ids = [r["frame_id"] for r in frames]
        active = self.tools.vln.active
        self.expected = active
        self.allowed = specs(window["final"], active, self.starts < self.cfg["max_starts"]
                             and ids[0] > self.last_cancel)
        state = dict(goal=self.cfg["goal"], operation_id=active, status="running" if active else "idle",
                     final=window["final"], last_results=self.feedback, model_notes=self.tools.notes[-2:],
                     units="相对上一帧，前左为正，米和度；静止范围不代表停稳")
        content = [dict(type="text", text=json.dumps(state, ensure_ascii=False))]
        for j, i in enumerate(ids, start):
            m = asdict(estimate(self.rows[j-1:j+1])) if j else None
            content.append(dict(type="text", text=f"#{i} "+json.dumps(m)))
            content.append(dict(type="image_url", image_url=dict(url=self.run.images[i])))
        messages = [dict(role="system", content=self.cfg["prompt"]), dict(role="user", content=content)]
        self.emit("pc", "planner.requested", dict(turn=self.turn, frames=ids, state=state,
                  tools=[t["function"]["name"] for t in self.allowed]), active)
        self.sent = time.monotonic()
        self.job = executor.submit(self.client.chat, messages, self.allowed)

    def cleanup(self, reason):
        if self.tools.vln.active:
            def cancel(kind, payload, operation):
                self.navigation(kind, dict(payload, reason=reason), operation)
            self.tools.vln.cancel(self.tools.vln.active, cancel)

    def receive(self, reply, age):
        self.feedback = []
        self.emit(self.client.source, "planner.completed", dict(message=reply.text, usage=reply.usage,
                  calls=[c.wire() for c in reply.calls], end_frame=self.window["end"],
                  age_s=round(age, 3), latency_ms=round((time.monotonic()-self.sent)*1000)), self.expected)
        if age > self.cfg["max_age_s"] or self.expected != self.tools.vln.active:
            self.errors += 1
            self.emit("pc", "inspection.discarded", dict(error="响应过期或操作编号发生变化"))
            if self.expected == self.tools.vln.active:
                self.cleanup("stale_review")
                self.last_cancel = self.tools.frame
            self.feedback = [dict(error="上次回复已丢弃，请根据新证据重新判断")]
            return
        ids = [c.id for c in reply.calls]
        if len(set(ids)) != len(ids) or self.seen.intersection(ids):
            raise ModelError("工具调用编号重复")
        self.seen.update(ids)
        allowed = {t["function"]["name"] for t in self.allowed}
        for call in reply.calls:
            if call.name not in allowed:
                self.errors += 1
                result = dict(error="当前状态不允许该工具或本轮重复调用")
                info = dict(tool_call_id=call.id, name=call.name, arguments=call.arguments)
                self.emit("pc", "tool.requested", info)
                self.emit("pc", "tool.failed", dict(info, **result))
            else:
                allowed.remove(call.name)
                result = self.invoke(call)
                if call.name == "start_vln" and "error" not in result:
                    self.starts += 1
                if call.name == "stop_vln" and "error" not in result:
                    self.last_cancel = self.tools.frame
            self.feedback.append(dict(name=call.name, result=result))
        if reply.text:
            self.feedback.append(dict(message=reply.text[:300]))

    def poll(self, executor):
        if self.job and self.job.done():
            try:
                self.receive(self.job.result(), time.monotonic()-self.window["due"])
            except ModelError as exc:
                self.errors += 1
                self.blocked = True
                self.emit(self.client.source, "planner.failed", dict(error=str(exc)))
                self.cleanup("model_failure")
            self.job = None
        if self.pending and not self.job:
            if self.blocked or time.monotonic()-self.pending["due"] > self.cfg["max_age_s"]:
                self.emit("pc", "inspection.skipped", dict(end_frame=self.pending["end"], reason="blocked_or_stale"))
                self.pending = None
            else:
                self.submit(executor)

    def play(self):
        self.emit("pc", "task.started", dict(**self.cfg, model=self.client.model, model_source=self.client.source,
                  archive=self.tools.archive.run_id, frame_count=len(self.rows)))
        self.origin = time.monotonic()
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                for index, row in enumerate(self.rows):
                    target = self.origin + (row["camera_stamp"] - self.rows[0]["camera_stamp"])
                    while (remaining := target-time.monotonic()) > 0:
                        self.poll(executor)
                        time.sleep(min(.025, remaining))
                    self.frame(index, time.monotonic()-self.origin)
                    self.poll(executor)
                while self.job or self.pending:
                    self.poll(executor)
                    time.sleep(.025)
        finally:
            self.cleanup("session_cleanup")
        self.emit("pc", "task.state_changed", dict(status="partial" if self.errors else "replay_finished",
                  errors=self.errors, starts=self.starts, message="归档播放结束，不代表到达或停稳"))
        return not self.errors
