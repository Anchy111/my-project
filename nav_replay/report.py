import json
from html import escape
from pathlib import Path
from uuid import uuid4

from .sources import ROOT


def static_log(runs):
    """Always visible until the interactive viewer initializes successfully."""
    parts = ['<h3>只读记录 · 可直接展开详情</h3>']
    for key, run in runs.items():
        parts.append(f'<h3>{escape(key)} · {len(run.events)} 条事件</h3>')
        for i, uri in run.images.items():
            if uri.startswith("data:image/jpeg;base64,"):
                parts.append(f'<img style="width:180px" alt="帧 {int(i)}" src="{escape(uri)}">')
        for event in run.events:
            p = event["payload"]
            label = f'{event["sequence"]} · {event["source"]} · {event["type"]} {p.get("name","")}'
            body = json.dumps(event, ensure_ascii=False, indent=2)
            parts.append(f'<details><summary>{escape(label)}</summary><pre>{escape(body)}</pre></details>')
    return "".join(parts)


def render(runs, live=False):
    if set(runs) in ({"endpoint"}, {"shadow"}, {"direction"}, {"adjust"}, {"turn"}, {"live_endpoint"}) or (runs and all(k.startswith("endpoint-") for k in runs)):
        run = next(iter(runs.values()))
        images = {}
        events = []
        for recording in runs.values():
            events.extend(recording.events)
            for i, uri in recording.images.items():
                if images.setdefault(i, uri) != uri:
                    raise ValueError("同一帧号的归档照片不一致")
        mode = run.events[0]["payload"].get("assessment")
        template = "memory.html" if mode in ("task_memory", "memory_tools") else "endpoint.html"
        if "shadow" in runs:
            template = "shadow.html"
        if "direction" in runs:
            template = "direction.html"
        if "adjust" in runs:
            template = "adjust.html"
        if "turn" in runs:
            template = "turn.html"
        if "live_endpoint" in runs:
            template = "live_endpoint.html"
        page = Path(__file__).with_name(template).read_text(encoding="utf-8")
        before, after = page.split("/*ARCHIVE*/null")
        safe = json.dumps(dict(events=events, images=images), ensure_ascii=False,
                          allow_nan=False).replace("<", r"\u003c")
        return (before.replace("<!--LOG-->", static_log(runs))
                .replace("img-src 'self'", "img-src 'self' data:") + safe + after)
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf-8")
    payload = {key: dict(events=r.events, images=r.images) for key, r in runs.items()}
    safe = json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
    version = "v0.6.1" if any(k == "motion" or k.startswith("planner") for k in runs) else "v0.6.0"
    page = template.replace("0.6.0　离线事件台", version[1:] + "　离线事件台")
    if live:
        page = page.replace("<title>", '<meta http-equiv="refresh" content="2"><title>')
    before, after = page.split("/*RECORDINGS*/")
    return before.replace("<!--LOG-->", static_log(runs)) + safe + after


def export(runs, *, folder=None):
    if folder is None:
        version = "v0.6.1" if any(k in ("motion","shadow","direction","adjust","turn","live_endpoint") or k.startswith(("planner","endpoint")) for k in runs) else "v0.6.0"
        folder = ROOT / "runs" / version / uuid4().hex[:12]
        folder.mkdir(parents=True)
    report = folder / "index.html"
    with report.open("x", encoding="utf-8") as stream:
        stream.write(render(runs))
    return report
