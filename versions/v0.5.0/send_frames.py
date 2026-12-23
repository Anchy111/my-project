"""Opt-in, bounded inference test. Never imported by the UI or observers."""
import argparse
import base64
import hashlib
import json
import time
from uuid import uuid4

import requests

from dog_logs import remote, device_host
from journal import ROOT, live_run
from vln import BASE, get, decode, finite
from navigate_planner.prompts import check_instruction

CAMERA = """
import time,base64
from go2_upload import ros_frames,jpeg
frames=ros_frames()
due=0
count=0
try:
    for sample in frames:
        if time.monotonic()<due:
            continue
        due=time.monotonic()+2
        print('JPEG '+base64.b64encode(jpeg(*sample)).decode(),flush=True)
        count+=1
        if count==6:
            break
finally:
    frames.close()
"""


def frames(host):
    code=base64.b64encode(CAMERA.encode()).decode()
    cmd=("source ~/wxj/dog_env.sh >&2 && "
         "export CYCLONEDDS_URI=file://$HOME/wxj/go2lidar_planner/cyclonedds_eth0.xml && "
         "cd ~/navigate_planner/v0.4.0 && echo "+code+" | base64 -d | "
         "timeout 45 ~/xfy/InternNav/internnav-env/bin/python -u -")
    with remote(host,cmd) as p:
        try:
            for line in p.stdout:
                if line.startswith(b"JPEG "):
                    yield base64.b64decode(line[5:].strip(),validate=True)
        finally:
            if p.poll() is None:
                p.terminate()


def run(j,client,images,instruction,expected=None):
    op=uuid4().hex[:10]
    cid=None
    j.append("pc","inference.started","六帧推理验证 · 未接入运动",op=op,instruction=instruction)
    try:
        if get(client,BASE,"/health").get("model_loaded") is not True or get(client,BASE,"/config")["config"]["policy"]!="traj5":
            raise ValueError("traj5 未就绪")
        if expected is not None and (not finite(expected) or time.time()-expected<60):
            raise ValueError("先前帧太新或无效")
        for i in range(1,7):
            raw=next(images,None)
            if not raw:
                raise ValueError("相机未提供足够帧，检查 SSH 和相机发布器")
            prev=get(client,BASE,"/frame")
            if (prev is not None and prev["ts"]!=expected) or (prev is None and expected is not None):
                raise ValueError("缓存被占用或发生变化，取消发送")
            cid=f"{op}-{i}"
            j.append("pc","inference.requested",f"POST /navigate · 第 {i} 帧",op=op,corr=cid,
                     instruction=instruction,reset=i==1,sha256=hashlib.sha256(raw).hexdigest())
            t=time.monotonic()
            response=client.post(BASE+"/navigate",files={"image":("camera.jpg",raw,"image/jpeg")},
                data={"data":json.dumps(dict(instruction=instruction,reset=i==1))},
                timeout=(5,30),allow_redirects=False)
            ms=round((time.monotonic()-t)*1000)
            if response.status_code!=200:
                raise ValueError("HTTP "+str(response.status_code))
            d=response.json()
            f=get(client,BASE,"/frame")
            if (not f or not finite(f["ts"]) or (expected is not None and f["ts"]<=expected)
                or f["instruction"]!=instruction or decode(f)[0]!=raw or d.get("status")!="ok"
                or any(d[k]!=f["decision"][k] for k in ("mode","waypoints","stop_prob"))):
                raise ValueError("响应和缓存未通过一致性校验")
            expected=f["ts"]
            j.append("vln","inference.response",f"HTTP 200 · 第 {i} 帧决策",op=op,corr=cid,
                     frame_ts=expected,mode=d["mode"],stop_prob=d["stop_prob"],
                     infer_time_ms=d.get("infer_time_ms"),duration_ms=ms)
            print(i,expected,d["mode"],d["stop_prob"],flush=True)
        j.append("pc","inference.completed","6 帧推理已核验 · 未执行运动",op=op)
    except Exception as exc:
        j.append("pc","inference.failed","测试中断 · "+str(exc),level="error",op=op,corr=cid)
        raise


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("run")
    p.add_argument("--ssh",default=device_host())
    p.add_argument("--instruction",default="Walk towards the brown wooden door and stop in front of it. Do not enter.")
    p.add_argument("--exclusive",required=True,action="store_true",help="确认独占，首帧重置历史")
    p.add_argument("--expected-ts",type=float,help="默认仅允许空缓存，复测填写本人旧实验的时间戳")
    args=p.parse_args()
    with requests.Session() as client:
        client.trust_env=False
        run(live_run(args.run),client,frames(args.ssh),check_instruction(args.instruction),args.expected_ts)
