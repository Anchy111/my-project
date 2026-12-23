"""Generate an offline evidence viewer. No API calls."""
import json
import hashlib
from pathlib import Path
import sys


def build(folder):
    events = [json.loads(line) for line in (folder/"events.jsonl").read_text(encoding="utf8").splitlines()]
    frames = events[0]["payload"]["frames"]
    predictions = [x["payload"] for x in events if x["type"]=="navigation.completed"]
    if len(frames)!=len(predictions) or events[-1]["type"]!="task.completed":
        raise ValueError("缺少预测或复核结果")
    for f,p in zip(frames,predictions):
        if (f["frame_id"]!=p["frame_id"] or f["image"]!=f"{p['frame_id']:03}.jpg"
            or hashlib.sha256((folder/f["image"]).read_bytes()).hexdigest()!=p["sha256"] or p["sha256"]!=f["sha256"]):
            raise ValueError("帧与推理结果不匹配")
    data=json.dumps(events,ensure_ascii=False,allow_nan=False).replace("<",r"\u003c")
    html=Path(__file__).with_name("viewer.html").read_text(encoding="utf8")
    (folder/"index.html").write_text(html.replace("/*EVENTS*/",data),encoding="utf8")


if __name__=="__main__":
    build(Path(sys.argv[1]))
