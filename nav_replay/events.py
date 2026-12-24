"""Schema v1 boundary. Only normalized, redacted records can enter a report."""
import base64
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import re

SECRET = re.compile(r"password|authorization|api.?key|bearer|cookie|secret|private.key|密钥|密码|sk-[\w.-]{8,}|(?:^|_)token$", re.I)


def redact(value):
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items() if not SECRET.search(k)}
    if isinstance(value, list):
        return [redact(x) for x in value]
    if isinstance(value, str):
        if SECRET.search(value):
            return "[已隐藏]"
        return re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[IP]", value)
    return value


@dataclass
class Recording:
    run_id: str
    events: list = field(default_factory=list)
    images: dict = field(default_factory=dict)
    ids: set = field(default_factory=set)

    def image(self, number, raw, digest):
        if type(number) is not int or number < 1 or not raw.startswith(b"\xff\xd8"):
            raise ValueError("帧号或 JPEG 文件头无效")
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f"帧 #{number} 校验失败")
        uri = "data:image/jpeg;base64," + base64.b64encode(raw).decode()
        if self.images.setdefault(number, uri) != uri:
            raise ValueError("重复帧内容冲突")

    def append(self, event):
        seq = len(self.events) + 1
        if type(event["schema_version"]) is not int or event["schema_version"] != 1:
            raise ValueError("不支持的事件版本")
        if event["run_id"] != self.run_id or type(event["sequence"]) is not int or event["sequence"] != seq:
            raise ValueError("运行编号不符或事件序号不连续")
        for key in ("event_id", "source", "type", "mode", "run_id"):
            if not isinstance(event[key], str) or not event[key].strip():
                raise ValueError(f"缺少有效的 {key}")
        if event["event_id"] in self.ids:
            raise ValueError("重复事件编号")
        stamp = event["occurred_at"]
        if stamp is not None and (not isinstance(stamp, str) or
                                  datetime.fromisoformat(stamp.replace("Z", "+00:00")).tzinfo is None):
            raise ValueError("时间缺少时区")
        if not isinstance(event["payload"], dict):
            raise ValueError("事件内容必须为对象")
        json.dumps(event, allow_nan=False)
        self.ids.add(event["event_id"])
        self.events.append(redact(event))

    def emit(self, source, kind, payload, *, mode="replay", stamp=None, **links):
        seq = len(self.events) + 1
        self.append(dict(schema_version=1, run_id=self.run_id, sequence=seq,
                         event_id=f"evt-{seq}", occurred_at=stamp, mode=mode,
                         source=source, type=kind, payload=payload, **links))

    def page(self, after=0, limit=200):
        if type(after) is not int or type(limit) is not int or not 0 <= after <= len(self.events) or not 1 <= limit <= 1000:
            raise ValueError("事件游标或页长无效")
        items = self.events[after:after + limit]
        return dict(events=items, next_sequence=after + len(items))
