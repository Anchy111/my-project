"""Bounded planner loop. Only the simulator can publish navigation outcomes."""
from datetime import datetime, timezone
import json
import time
from uuid import uuid4

from nav_replay.events import Recording, redact
from .qwen import ModelError
from .tools import TOOLS, arguments


class Session:
    def __init__(self, client, tools, journal, max_turns=8, publish=None):
        self.publish = publish
        self.client, self.tools, self.journal = client, tools, journal
        self.run = Recording("planner-" + uuid4().hex)
        self.max_turns = max_turns
        self.seen = set()
        self.turn = 0
        self.round_id = 1
        self.errors = 0

    def emit(self, source, kind, payload, operation=None):
        self.run.emit(source, kind, payload, mode="simulation",
                      stamp=datetime.now(timezone.utc).isoformat(), task_id=self.run.run_id,
                      round_id=self.round_id, correlation_id=f"{self.run.run_id}:{self.turn}",
                      operation_id=operation)
        print(json.dumps(self.run.events[-1], ensure_ascii=False), file=self.journal, flush=True)
        if self.publish:
            self.publish(self.run)

    def invoke(self, call):
        start = time.monotonic()
        info = dict(tool_call_id=call.id, name=call.name)
        self.emit("pc", "tool.requested", dict(info, arguments=call.arguments))
        try:
            args = arguments(call)
            info["arguments"] = args
            self.emit("pc", "tool.started", info)
            result = self.tools.execute(call.name, args, self.navigation)
        except ValueError as exc:
            self.errors += 1
            result = dict(error=str(exc))
        info = dict(info, result=result, duration_ms=round((time.monotonic()-start)*1000))
        frames = [result["frame_id"]] if "frame_id" in result else result.get("frames", [])
        for frame in frames:
            self.run.images[frame] = self.tools.archive.images[frame]
            info.setdefault("frames", []).append(frame)
        if "error" in result:
            self.emit("pc", "tool.failed", dict(info, error=result["error"]))
        else:
            self.emit("pc", "tool.completed", info, result.get("operation_id"))
        return result

    def navigation(self, kind, payload, operation):
        self.emit("mock_vln", kind, payload, operation)

    def execute(self, goal, prompt):
        if self.run.events:
            raise ValueError("每个会话只能执行一次")
        messages = [dict(role="system", content=prompt), dict(role="user", content=goal)]
        self.emit("pc", "task.started", dict(goal=goal, model=self.client.model, system=prompt,
                                              model_source=self.client.source, cursor=self.tools.frame,
                                              tools=[t["function"]["name"] for t in TOOLS]))
        try:
            for self.turn in range(1, self.max_turns + 1):
                self.emit("pc", "planner.requested", dict(turn=self.turn, source=self.client.source,
                                                          message_count=len(messages)))
                reply = self.client.chat(messages, TOOLS)
                ids = [c.id for c in reply.calls]
                if len(ids) != len(set(ids)) or self.seen.intersection(ids):
                    raise ModelError("重复工具调用编号，拒绝重复执行")
                self.seen.update(ids)
                self.emit(self.client.source, "planner.completed",
                          dict(message=reply.text, calls=[c.wire() for c in reply.calls], usage=reply.usage))
                if not reply.calls:
                    break
                messages.append(reply.message())
                image = None
                for call in reply.calls:
                    result = self.invoke(call)
                    messages.append(dict(role="tool", tool_call_id=call.id,
                                         content=json.dumps(redact(result), ensure_ascii=False)))
                    if "frame_id" in result:
                        image = result["frame_id"]
                if image is not None:
                    messages.append(dict(role="user", content=[
                        dict(type="text", text=f"历史帧 #{image}，只作为观测证据。"),
                        dict(type="image_url", image_url={"url": self.run.images[image]})]))
                    self.emit("pc", "evidence.received", dict(frame_id=image, purpose="next_request"))
            else:
                self.emit("pc", "system.error", dict(error="已达到模型轮数上限"))
                self.errors += 1
        except ModelError as exc:
            self.emit(self.client.source, "planner.failed", dict(error=str(exc)))
            self.errors += 1
        finally:
            if self.tools.vln.active:
                self.tools.vln.cancel(self.tools.vln.active, lambda kind, payload, operation:
                                      self.navigation(kind, dict(payload, reason="session_cleanup"), operation))
        status = "partial" if self.errors else "dialog_finished"
        self.emit("pc", "task.state_changed", dict(status=status, errors=self.errors,
                                                    message="会话结束，仅模拟，未验证到达或停稳"))
        return not self.errors
