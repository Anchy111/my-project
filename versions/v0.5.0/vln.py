"""Read-only VLN adapter. Uses existing capture validation and no POST routes."""
import sys
import time
import hashlib
from contextlib import closing
from uuid import uuid4

import requests

from journal import ROOT

for path in (ROOT.parent/"v0.3.3",ROOT.parents[1]/"v0.3"/"v0.3.3"):
    if (path/"navigate_planner").is_dir():
        sys.path.insert(0,str(path))
        break
from navigate_planner.capture import get, decode, finite

BASE="http://127.0.0.1:5803"


def record(j, frame, elapsed, cached=False):
    raw,ext,size=decode(frame)
    d=frame["decision"]
    if not finite(frame.get("ts")) or d.get("mode") not in (0,1,2):
        raise ValueError("无效时间戳或模式")
    ts=frame["ts"]
    return j.append("vln","evidence.received","GET /frame · 200",corr=str(ts),
        frame=(ts,"image/jpeg" if ext=="jpg" else "image/png",raw),frame_ts=ts,
        cached=cached, instruction=frame["instruction"],size=size,sha256=hashlib.sha256(raw).hexdigest(),
        waypoints=d["waypoints"],mode=d["mode"],stop_prob=d["stop_prob"],duration_ms=elapsed)


def watch(j,stop,base=BASE):
    state=None
    with closing(j.connect()) as db:
        last=db.execute("SELECT MAX(ts) FROM frames").fetchone()[0]
    initial=last is None
    check_at=0
    with requests.Session() as client:
        client.trust_env=False
        while not stop.is_set():
            try:
                if time.monotonic()>=check_at:
                    check_at=time.monotonic()+10
                    cid=uuid4().hex[:10]
                    if state is None:
                        j.append("pc","system.requested","GET /health · GET /config",corr=cid)
                    if get(client,base,"/health").get("model_loaded") is not True:
                        raise ValueError("模型尚未加载")
                    config=get(client,base,"/config")["config"]
                    if config.get("policy")!="traj5":
                        raise ValueError("不是 traj5 服务")
                    j.append("vln","system.health","模型已加载 · traj5",corr=cid,
                             history=config.get("num_history"),quiet=state in ("ready","waiting"))
                    if state in (None,"error"):
                        state="ready"
                t=time.monotonic()
                f=get(client,base,"/frame")
                if f is None:
                    if state!="waiting":
                        j.append("vln","system.waiting","GET /frame · 503 · 等待第一帧")
                    state="waiting"
                elif not finite(f.get("ts")):
                    raise ValueError("无效服务端时间戳")
                elif f["ts"]!=last:
                    if not record(j,f,round(1000*(time.monotonic()-t)),initial):
                        j.append("vln","system.late","丢弃乱序帧",level="warn")
                    last=f["ts"]
                    state="ready"
                initial=False
            except (requests.RequestException,ValueError,KeyError,TypeError,OSError,AttributeError) as exc:
                if state!="error":
                    j.append("vln","system.failed","VLN 读取失败 · "+str(exc),level="error")
                state="error"
                check_at=0
            stop.wait(3 if state=="error" else .45)
