"""Stage 8. Bounded Qwen function calls scoped to the current verification."""
import json
import time

from nav_replay.events import redact
from .endpoint import Endpoint
from .managed import ManagedEndpoint
from .memory_tools import MemoryTools, tool_specs
from .qwen import ModelError


class RetrievalEndpoint(ManagedEndpoint):
    mode = "memory_tools"

    def scenario(self, case):
        self.retriever = None
        return super().scenario(case)

    def context(self, phase):
        packet = super().context(phase)
        if phase == "verifier":
            keep = {"goal","instruction","stop","observation"}
            latest = {r["kind"]:r for r in packet["records"] if r["kind"] in keep}
            packet["records"] = list(latest.values())
        return packet

    def trace(self, source, kind, **payload):
        # Tool exchanges belong to the open verifier request, not new navigation rounds.
        Endpoint.emit(self, source, kind, dict(payload, task_state=self.manager.state))

    def save(self, kind, data, source):
        item = self.manager.memory.save(kind,data,source=source,seq=len(self.run.events)+1,
                                        round_id=self.round,operation=self.operation)
        self.trace("memory","memory.saved",item=item)
        return item

    def exchange(self, reply, messages, images, read_ids, step):
        ids = [c.id for c in reply.calls]
        if len(ids) != len(set(ids)) or self.retriever.seen.intersection(ids):
            raise ModelError("工具调用编号重复，终止当前验收")
        messages.append(reply.message())
        extra = []
        for call in reply.calls:
            details = dict(tool_call_id=call.id,name=call.name,step=step,arguments=call.arguments)
            self.trace("qwen","tool.requested",**details)
            start = time.monotonic()
            try:
                self.trace("pc","tool.started",**details)
                result = self.retriever.execute(call,self.save)
                read_ids.update(result["memory_ids"])
                if call.name=="get_frame":
                    frame = result["frame_id"]
                    self.run.images[frame] = self.archive.images[frame]
                    extra.append(frame)
                self.trace("pc","tool.completed",**details,result=result,
                           duration_ms=round((time.monotonic()-start)*1000))
            except (ValueError, KeyError) as exc:
                result = dict(error=str(exc))
                self.trace("pc","tool.failed",**details,**result)
            messages.append(dict(role="tool",tool_call_id=call.id,
                                 content=json.dumps(redact(result),ensure_ascii=False)))
        if extra:
            parts = []
            for frame in extra:
                images.append(("历史比对",frame))
                parts.extend([dict(type="text",text=f"工具返回的历史帧 #{frame}，不是当前帧。"),
                              dict(type="image_url",image_url={"url":self.run.images[frame]})])
            messages.append(dict(role="user",content=parts))

    def send(self, messages, phase, images):
        if phase != "verifier":
            return super().send(messages,phase,images)
        if self.retriever is None:
            self.retriever = MemoryTools(self.manager,self.rows)
        frame = images[0][1]
        self.retriever.index(frame,self.save)
        pictures = list(images)
        chat = [dict(role="system",content=self.cfg["retrieve"]), messages[1]]
        read_ids = set()
        for step in range(1,4):
            start = time.monotonic()
            reply = self.request(chat,"retrieve",pictures,tools=tool_specs(),
                                 retrieved=sorted(read_ids),step=step)
            self.trace(self.client.source,"retrieval.completed",step=step,usage=reply.usage,
                       latency_ms=round((time.monotonic()-start)*1000),message=reply.text,
                       calls=[call.wire() for call in reply.calls])
            if not reply.calls:
                break
            self.exchange(reply,chat,pictures,read_ids,step)
        # Only the final structured response is allowed to affect the task manager.
        chat[0] = messages[0]
        chat.append(dict(role="user",content=self.cfg["finish"]+f" 当前帧为 #{frame}。"))
        return self.request(chat,"verifier",pictures,retrieved=sorted(read_ids))
