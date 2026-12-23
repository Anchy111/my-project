"""Replay an archived Go2 sequence against one dedicated VLN instance."""
import argparse
import json
import math
import sys
import time
from pathlib import Path
from datetime import datetime
from uuid import uuid4

import requests

ROOT = Path(__file__).resolve().parent
OLD = ROOT.parent/"v0.4.2"
sys.path.insert(0,str(OLD))
from experiment import BASE, get, now, read_batch, timestamp, validate_cache


def reference():
    events = [json.loads(x) for x in (OLD/"runs/batch-e37864f418/events.jsonl").read_text(encoding="utf8").splitlines()]
    task, plan = (e["payload"] for e in events[:2])
    source=OLD/"runs/go2-20261222-205516-8e327"
    rows=read_batch(source)
    times=[datetime.fromisoformat(r["received_at"]) for r in rows]
    if task["source"]!=source.name or len(rows)!=41 or any(b<=a for a,b in zip(times,times[1:])):
        raise ValueError("采集来源、帧数或时间顺序不匹配")
    prior={e["payload"]["frame_id"]:e["payload"] for e in events if e["type"]=="navigation.completed"}
    if len(prior)!=7 or any(rows[i-1]["sha256"]!=p["sha256"] for i,p in prior.items()):
        raise ValueError("基线校验失败")
    return task,plan["result"]["instruction"],rows,prior


def step(s, expected, row, instruction, reset):
    if timestamp(s,BASE)!=expected:
        raise ValueError("其他客户端改变了缓存，终止本轮")
    start=time.monotonic()
    response=s.post(BASE+"/navigate",timeout=(5,120),allow_redirects=False,
        files={"image":(row["image"],row["raw"],"image/jpeg")},
        data={"data":json.dumps(dict(instruction=instruction,reset=reset))})
    response.raise_for_status()
    d=response.json()
    elapsed=round((time.monotonic()-start)*1000,2)
    pts=d["waypoints"]
    if (d["status"]!="ok" or len(pts)!=5 or not all(len(p)==3 and all(map(math.isfinite,p)) for p in pts)
        or not 0<=d["stop_prob"]<=1 or d["mode"] not in (0,1,2)):
        raise ValueError("无效推理响应")
    frame=get(s,BASE,"/frame")
    validate_cache(expected,frame,d,row["raw"],instruction)
    if frame["ts"]<=expected:
        raise ValueError("缓存时间异常")
    return dict(ts=frame["ts"],raw=d,reset=reset,roundtrip_ms=elapsed)


def run(s, expected, out):
    task, instruction, rows, prior=reference()
    cfg=get(s,BASE,"/config")["config"]
    if not get(s,BASE,"/health")["model_loaded"] or cfg["policy"]!="traj5" or cfg["num_history"]<1:
        raise ValueError("历史模型未就绪")
    if timestamp(s,BASE)!=expected or time.time()-expected<60:
        raise ValueError("缓存较新或发生变化")
    time.sleep(2)
    out.mkdir(parents=True)
    print(out,flush=True)
    seq=0
    def log(kind,payload):
        nonlocal seq
        seq+=1
        event=dict(schema_version=1,run_id=out.name,event_id=f"evt-{seq}",sequence=seq,
            operation_id="history-01",mode="replay",occurred_at=now(),type=kind,
            source="traj5" if kind=="navigation.progress" else "pc",payload=payload)
        with (out/"events.jsonl").open("a",encoding="utf8") as stream:
            print(json.dumps(event,ensure_ascii=False,allow_nan=False),file=stream)
    log("navigation.started",dict(instruction=instruction,goal=task["goal"],source=task["source"],
        config={k:cfg[k] for k in ("num_history","num_near_frames","resize","policy","history_resize")},
        motion_sent=False,baseline="batch-e37864f418"))
    hits=0
    first=None
    try:
        for i,row in enumerate(rows,1):
            result=step(s,expected,row,instruction,i==1)
            expected=result["ts"]
            d=result["raw"]
            hits=hits+1 if d["stop_prob"]>=.5 else 0
            if hits>=2 and first is None:
                first=i
            (out/row["image"]).write_bytes(row["raw"])
            metadata={k:v for k,v in row.items() if k!="raw"}
            log("navigation.progress",dict(**metadata,**result,hits=hits,first_stop=first,
                baseline=prior[i]["raw"] if i in prior else None))
            print(i,d["mode"],round(d["stop_prob"],4),hits,round(math.degrees(d["waypoints"][-1][2]),1),flush=True)
    except Exception as exc:
        log("navigation.failed",dict(frame_id=i,error=type(exc).__name__))
        raise
    log("navigation.completed",dict(first_stop=first,count=len(rows),motion_sent=False))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--expected-ts",type=float,required=True)
    p.add_argument("--new-test",action="store_true",required=True,help="专用 VLN 测试实例，首帧重置")
    args=p.parse_args()
    with requests.Session() as client:
        client.trust_env=False
        run(client,args.expected_ts,ROOT/"runs"/("history-"+uuid4().hex[:10]))
