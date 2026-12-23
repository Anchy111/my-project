"""Static Go2 replay. No robot interface."""
import argparse
import hashlib
import json
import math
import sys
import time
from pathlib import Path
from uuid import uuid4

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "v0.3.3"))
from navigate_planner.capture import get, now
from navigate_planner.llm_api import chat, image_part
from navigate_planner.verify import prepare
from navigate_planner.prompts import check_instruction
from probe import timestamp, validate_cache

BASE = "http://127.0.0.1:5803"
GOAL = "走到棕色木门前停下，不要进门。"


def read_batch(folder):
    rows = [json.loads(s) for s in (folder/"frames.jsonl").read_text(encoding="utf8").splitlines()]
    if not rows:
        raise ValueError("缺少采集帧")
    for i, row in enumerate(rows, 1):
        if row["frame_id"] != i or row["image"] != f"{i:03}.jpg":
            raise ValueError("索引不匹配")
        row["raw"] = (folder/row["image"]).read_bytes()
        if hashlib.sha256(row["raw"]).hexdigest() != row["sha256"]:
            raise ValueError("原图校验失败")
    return rows


def ask(prompt, folder, ids):
    content = [dict(type="text", text=prompt)]
    for i in ids:
        f = folder/f"{i:03}.jpg"
        content.extend([dict(type="text", text=f"原始帧 {i}"), image_part(prepare(f, GOAL), f)])
    start = time.monotonic()
    ans, usage = chat([dict(role="user", content=content)], structured=True)
    return dict(result=json.loads(ans["content"]), usage=usage,
                duration_ms=round(1000*(time.monotonic()-start)), frames=ids)


def infer(client, expected, row, instruction, first):
    if timestamp(client, BASE) != expected or (first and time.time()-expected < 60):
        raise ValueError("VLN 缓存较新或已被其他客户端更新")
    time.sleep(2)
    if timestamp(client, BASE) != expected:
        raise ValueError("缓存变化，取消测试")
    start = time.monotonic()
    response = client.post(BASE+"/navigate", timeout=(5,120), allow_redirects=False,
        files={"image":(row["image"],row["raw"],"image/jpeg")},
        data={"data":json.dumps(dict(instruction=instruction,reset=True))})
    response.raise_for_status()
    result = response.json()
    elapsed = round((time.monotonic()-start)*1000,2)
    pts = result["waypoints"]
    if result["status"]!="ok" or len(pts)!=5 or not all(len(p)==3 and all(map(math.isfinite,p)) for p in pts):
        raise ValueError("无效轨迹")
    frame = get(client, BASE, "/frame")
    validate_cache(expected,frame,result,row["raw"],instruction)
    x,y,t = pts[-1]
    return dict(frame_id=row["frame_id"], sha256=row["sha256"], ts=frame["ts"], roundtrip_ms=elapsed,
                forward_cm=round(100*x,2), left_cm=round(100*y,2), yaw_deg=round(math.degrees(t),2),
                raw=result)


def review(out, instruction, predictions):
    summary = [dict(id=p["frame_id"],mode=p["raw"]["mode"],stop=round(p["raw"]["stop_prob"],6),
                    points=[[round(x*100,1),round(y*100,1),round(math.degrees(t),1)] for x,y,t in p["raw"]["waypoints"]])
               for p in predictions]
    return ask(f"""你是单帧导航决策复核员。目标为{GOAL} 指令为 {instruction}
不同视角独立重置推理，未执行动作。每个点是[前向厘米,左向厘米,相对朝向度]，负为右。
mode 0直行 1左转 2右转。请依据图中目标方位、障碍、轨迹方向和跨帧波动给出简短中文判断。
不可推断已到达、真实距离或安全可通行，不要将不同预测相加。输出 JSON 包含 observation、reason、
verdict (CONSISTENT/REVIEW/INCONSISTENT)、need_rewrite (布尔)、suggested_instruction (必要时保留目标和禁止进入的英文改写，否则null)。
请按图给出 per_frame 数组，每项含 id、target_side（left/center/right）、assessment（中文）。
{json.dumps(summary)}""",out,[p["frame_id"] for p in predictions])


def run(source,expected,client,out,ids):
    batch=read_batch(source)
    if len(set(ids))!=len(ids) or not 1<=len(ids)<=9 or min(ids)<1 or max(ids)>len(batch):
        raise ValueError("请选择 1 到 9 个不同的原始帧号")
    rows=[batch[i-1] for i in ids]
    if get(client,BASE,"/health").get("model_loaded") is not True or get(client,BASE,"/config")["config"]["policy"]!="traj5":
        raise ValueError("模型未就绪")
    if timestamp(client,BASE)!=expected or time.time()-expected<60:
        raise ValueError("缓存异常，取消测试")
    for row in rows:
        (out/row["image"]).write_bytes(row["raw"])
    events=[]
    def log(kind, origin, payload, op=None):
        n=len(events)+1
        event=dict(run_id=out.name, schema_version=1, sequence=n, event_id=f"evt-{n}",
                   occurred_at=now(), mode="replay", type=kind, source=origin, operation_id=op,payload=payload)
        with (out/"events.jsonl").open("a",encoding="utf8") as stream:
            print(json.dumps(event,ensure_ascii=False,allow_nan=False),file=stream)
        events.append(event)

    log("task.started","pc",dict(goal=GOAL,source=source.name,motion_sent=False,
        frames=[{k:v for k,v in r.items() if k!="raw"} for r in rows]))
    plan=ask(f"""根据图像为 VLN 规划。用户目标为{GOAL}。返回 JSON，包含 observation 中文可见依据及 instruction 单行简洁英文祈使句。
多张图是同一目标的不同视角，生成通用指令，不指定固定左右方向。
保留棕色木门、在门前停下和不进入的约束，用 Stop 和 Do not enter。目标不可见返回 null。""",out,ids)
    log("planner.completed","qwen",plan)
    instruction=check_instruction(plan["result"]["instruction"])
    if not all(word in instruction.lower() for word in ["door","stop","do not enter"]):
        raise ValueError("缺少目标或终点约束")
    print(instruction,flush=True)
    predictions=[]
    for row in rows:
        op="frame-"+str(row["frame_id"])
        log("navigation.requested","pc",dict(frame_id=row["frame_id"],instruction=instruction,reset=True),op)
        pred=infer(client,expected,row,instruction,not predictions)
        expected=pred["ts"]
        predictions.append(pred)
        log("navigation.completed","traj5",pred,op)
        print(op,pred["raw"]["mode"],pred["forward_cm"],pred["left_cm"],pred["yaw_deg"],flush=True)
    audit=review(out,instruction,predictions)
    log("verifier.completed","qwen",audit)
    print(json.dumps(audit,ensure_ascii=False))
    log("task.completed","pc",dict(state="回放完成",motion_sent=False))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",required=True,type=Path)
    parser.add_argument("--ids",required=True,type=int,nargs="+")
    parser.add_argument("--expected-ts",required=True,type=float)
    parser.add_argument("--online",action="store_true",required=True)
    parser.add_argument("--new-test",action="store_true",required=True,help="重置专用 VLN 服务器")
    args=parser.parse_args()
    load_dotenv(ROOT.parent/"v0.2"/".env",interpolate=False,encoding="utf-8-sig")
    out=ROOT/"runs"/("batch-"+uuid4().hex[:10])
    out.mkdir(parents=True)
    print(out,flush=True)
    with requests.Session() as client:
        client.trust_env=False
        run(args.source,args.expected_ts,client,out,args.ids)
    from report import build
    build(out)
