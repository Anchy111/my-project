"""Generate a self-contained read-only console from configured JSONL logs."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOGS = ROOT.parent / "v0.2" / "runs"
KINDS = {"start":"task.started", "navigation_end":"navigation.completed",
         "stopped":"robot.stopped", "verdict":"verifier.completed", "recheck":"verifier.completed"}
PRIVATE = re.compile(r"authorization|password|secret|api.?key|access.token|reasoning|thinking|chain.of.thought|image_b64|cookie|private.key",re.I)


def clean(obj):
    if isinstance(obj, dict):
        return {k:clean(v) for k,v in obj.items() if not PRIVATE.search(k)}
    if isinstance(obj, list):
        return list(map(clean,obj))
    if isinstance(obj, str):
        return re.sub(r"(?i)(?:sk-[\w.-]+|bearer\s+\S+|(?:password|api[_-]?key|token)\s*[:=]\s*\S+)", "[已隐藏]", obj)
    return obj


class JsonlReplaySource:
    def __init__(self, root):
        self.root = root.resolve()

    def read(self, path):
        if not path.resolve().is_relative_to(self.root) or path.name != "events.jsonl":
            raise ValueError("仅允许配置目录的 events.jsonl")
        run = dict(id=path.parent.name, events=[], errors=[])
        errors, events = run["errors"], run["events"]
        seen, seqs = set(), set()
        try:
            lines = path.read_bytes().splitlines()
        except OSError:
            errors.append("缺失或无法读取 events.jsonl")
            return run
        if not lines:
            errors.append("日志为空")
        mode = "unknown"
        for n,line in enumerate(lines,1):
            try:
                r = clean(json.loads(line.decode("utf-8-sig")))
                if not isinstance(r,dict):
                    raise ValueError("应为事件对象")
                if r.get("schema_version",1)!=1:
                    raise ValueError("未知事件版本")
                if "kind" in r:
                    kind = r["kind"]
                    if kind=="start":
                        mode = {"replay":"replay","simulation":"simulation"}.get(r.get("source"),"unknown")
                    typ = KINDS.get(kind,"system."+kind)
                    if kind=="navigation_end" and r.get("data",{}).get("reason")!="arrived":
                        typ="navigation.ended"
                    seq, payload = n, r
                    event_mode = mode
                else:
                    typ, seq, payload = r["type"],r["sequence"],r["payload"]
                    event_mode=r.get("mode","unknown")
                eid = r["event_id"]
                if not isinstance(eid,str) or not eid or not isinstance(typ,str) or type(seq)!=int or seq<1 or not isinstance(payload,dict):
                    raise ValueError("编号、类型或内容无效")
                if not isinstance(payload.get("data",{}),dict):
                    raise ValueError("data 格式错误")
                if eid in seen:
                    errors.append(f"第 {n} 行 · 重复事件已忽略")
                    continue
                if seq in seqs or (events and seq<events[-1]["sequence"]):
                    errors.append(f"第 {n} 行 · 序号重复或乱序")
                seen.add(eid)
                seqs.add(seq)
                events.append(dict(schema_version=1,run_id=run["id"],sequence=seq,event_id=eid,
                    occurred_at=r.get("occurred_at",r.get("time")),source=r.get("source"),
                    type=typ, mode=event_mode,payload=payload, **{k:r.get(k) for k in
                    ("task_id","round_id","operation_id","correlation_id","tool_call_id")}))
            except (TypeError,ValueError,KeyError,AttributeError) as exc:
                errors.append(f"第 {n} 行 · {exc}")
        events.sort(key=lambda e:e["sequence"])
        if any(e["source"]=="mock_vln" and "kind" in e["payload"] for e in events):
            for e in events:
                if e["mode"]=="unknown" and "kind" in e["payload"]:
                    e["mode"]="simulation"
        return run

    def load(self):
        paths = sorted(p for p in self.root.rglob("events.jsonl") if p.resolve().is_relative_to(self.root))
        return [self.read(p) for p in paths] or [dict(id="无记录",errors=["未找到 events.jsonl"],events=[])]


def build():
    runs=JsonlReplaySource(LOGS).load()
    data=json.dumps(runs,ensure_ascii=False,allow_nan=False).replace("<",r"\u003c")
    out=ROOT/"runs"/"console.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text((ROOT/"template.html").read_text(encoding="utf8").replace("/*DATA*/",data),encoding="utf8")
    print(out,len(runs),"runs",sum(len(r["events"]) for r in runs),"events")


if __name__=="__main__":
    build()
