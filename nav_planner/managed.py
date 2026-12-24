"""Shared lifecycle for planning, simulated execution, evidence and verification."""
import base64
from copy import deepcopy
import hashlib

from .endpoint import routes, checked_route
from .task_memory import TaskManager
from .visual_endpoint import VisualEndpoint


class ManagedEndpoint(VisualEndpoint):
    mode = "task_memory"

    def scenario(self, case):
        self.manager = TaskManager(self.task)
        return super().scenario(case)

    def emit(self, source, kind, payload, operation=None):
        if not self.task:
            return super().emit(source, kind, payload, operation)
        manager = self.manager
        item = manager.apply(self.task, kind, payload, seq=len(self.run.events)+1, source=source,
                             round_id=self.round, operation=operation or self.operation,
                             correlation=self.correlation)
        super().emit(source, kind, dict(payload, task_state=manager.state), operation)
        if item:
            super().emit("memory", "memory.saved", dict(item=item, task_state=manager.state), operation)

    def initial_instruction(self, target, goal):
        result = self.ask("initial", self.cfg["initial"], dict(allowed=routes(target)), [])
        text = checked_route(target, result.get("instruction"), None)
        self.emit("manager", "instruction.validated", dict(instruction=text, goal=goal))
        return text

    def alternatives(self, target, current):
        return [route for route in routes(target) if route != current]

    def context(self, phase):
        return self.manager.context(phase)

    def ask(self, phase, prompt, context, images):
        # Use only task-local projections. No replay labels, previous photos, or global search.
        packet = dict(task_memory=self.context(phase))
        if "allowed" in context:
            packet["allowed"] = context["allowed"]
        if images:
            packet["frame_id"] = images[0][1]
        return super().ask(phase, self.cfg["context"]+"\n"+prompt, packet, images)

    def send(self, messages, phase, images):
        return self.request(messages, phase, images)

    def request(self, messages, phase, images, *, tools=None, **metadata):
        def audit(body):
            audit_body = deepcopy(body)
            photos = [part for msg in audit_body["messages"] if isinstance(msg.get("content"), list)
                      for part in msg["content"] if part["type"] == "image_url"]
            if len(photos) != len(images):
                raise ValueError("请求图片数量不一致")
            for part, (_, frame) in zip(photos, images):
                uri = part["image_url"]["url"]
                if uri != self.run.images[frame]:
                    raise ValueError("请求图片与归档不符")
                raw = base64.b64decode(uri.split(",",1)[1], validate=True)
                part["image_url"]["url"] = dict(frame_id=frame, bytes=len(raw),
                                                 sha256=hashlib.sha256(raw).hexdigest())
            super(ManagedEndpoint, self).emit("pc", "model.prepared",
                dict(phase=phase, body=audit_body, frames=[i for _, i in images],
                     task_state=self.manager.state, **metadata))
        return self.client.chat(messages, tools=tools, structured=not tools, before_send=audit)
