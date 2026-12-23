"""Online Qwen, archived Go2 observations. No navigation or robot interface."""
import argparse
import base64
import hashlib
import json
import sys
import time
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/"v0.5.0"))
from journal import live_run
from vln import finite
from navigate_planner.llm_api import chat
from navigate_planner.plan import plan
from navigate_planner.prompts import schema

GOAL="走到棕色木门前停下，不要进门。"


def evidence(j,op):
    requests={}
    responses=[]
    frames={}
    complete=False
    cursor=0
    while True:
        page=j.events(cursor,200)
        for e in page:
            p=e["payload"]
            cursor=e["sequence"]
            if e["type"]=="evidence.received":
                frames[p["frame_ts"]]=p
            if e["operation_id"]!=op:
                continue
            if e["type"]=="inference.requested":
                requests[e["correlation_id"]]=p
            elif e["type"]=="inference.response":
                responses.append(e)
            elif e["type"]=="inference.completed":
                complete=True
        if len(page)<200:
            break
    if not complete or len(responses)!=6 or len(requests)!=6:
        raise ValueError("未找到完整的六帧测试")
    rows={}
    for e in responses:
        p=frames[e["payload"]["frame_ts"]]
        req=requests[e["correlation_id"]]
        i=p["frame_id"]
        mime,raw=j.frame(i)
        if not (p["sha256"]==req["sha256"]==hashlib.sha256(raw).hexdigest()
                and req["instruction"]==p["instruction"] and i not in rows
                and mime in ("image/jpeg","image/png")):
            raise ValueError("照片和原始请求不匹配")
        rows[i]=(p,mime,raw)
    return rows


def execute(name,args,rows,loaded):
    if name=="read_journey_log" and args=={}:
        return {"instruction":next(iter(rows.values()))[0]["instruction"],
                "motion_sent":False,"frames":[dict(id=i,mode=p["mode"],stop_prob=round(p["stop_prob"],4))
                    for i,(p,_,_) in rows.items()]}
    if name=="get_frames" and isinstance(args,dict) and set(args)=={"ids"}:
        ids=args["ids"]
        if (isinstance(ids,list) and 1<=len(ids)<=3
            and all(type(i) is int and i in rows and i not in loaded for i in ids)
            and len(set(ids))==len(ids)):
            loaded.extend(ids)
            return {"frames":ids,"bytes":[len(rows[i][2]) for i in ids],"delivery":"final_visual_request"}
    raise ValueError("工具或帧参数超出授权范围")


def validate(result,ids):
    if not isinstance(result,dict) or result.get("verdict") not in ("CORRECT","INCORRECT","UNCERTAIN"):
        raise ValueError("无效视觉判断")
    refs=result.get("evidence_frames")
    if not isinstance(refs,list) or not refs or not all(type(i) is int and i in ids for i in refs):
        raise ValueError("无效证据引用")
    obs=result.get("observation")
    if not isinstance(obs,str) or not obs.strip():
        raise ValueError("缺少观察")
    return result["verdict"],obs,refs


def run(j,op,ask=chat,goal=GOAL):
    rows=evidence(j,op)
    rid="review-"+uuid4().hex[:10]
    total=0
    def emit(source,kind,message,**kw):
        j.append(source,kind,message,op=rid,replay_id=rid,original_operation=op,**kw)
        print(kind,message,flush=True)

    def request(kind,messages,**options):
        nonlocal total
        cid=uuid4().hex[:12]
        emit("pc",kind+".requested",{"planner":goal,"model":"请求选择只读工具",
             "verifier":"复核六帧中的终点位置 · 无停稳反馈"}[kind],corr=cid)
        start=time.monotonic()
        try:
            msg,usage=ask(messages,**options)
            duration=round((time.monotonic()-start)*1000)
            counts={k:v for k,v in usage.items() if k in ("total_tokens","completion_tokens","prompt_tokens") and finite(v)}
            total+=counts.get("total_tokens",0)
            return msg,dict(corr=cid,usage=counts,duration_ms=duration)
        except Exception as exc:
            emit("qwen",kind+".failed",type(exc).__name__,corr=cid,level="error")
            raise

    try:
        def planner(messages,**opts):
            msg,meta=request("planner",messages,**opts)
            plan_meta.update(meta)
            return msg,meta["usage"]
        plan_meta={}
        instruction,_=plan(goal,planner)
        emit("qwen","planner.completed","建议指令 · 未下发",instruction=instruction,
             recorded_instruction=next(iter(rows.values()))[0]["instruction"],**plan_meta)
        messages=[{"role":"system","content":"这是离线回放验收。请按要求逐次调用工具，每次只调用一个。先读取路程日志，再分批提取所有帧，图片统一在最终视觉请求中提供。"},
                  {"role":"user","content":goal+" 请先调用 read_journey_log，不要回答文字。"}]
        loaded=[]
        ids=list(rows)
        for turn in range(3):
            name="read_journey_log" if turn==0 else "get_frames"
            wanted=ids[(turn-1)*3:turn*3] if turn else []
            if wanted:
                messages.append({"role":"user","content":f"现在调用 get_frames 取回 {wanted}，一次取完这三帧。"})
            msg,meta=request("model",messages,tools=[schema(name,wanted or None)])
            calls=msg.get("tool_calls") or []
            if len(calls)!=1 or calls[0].get("type")!="function" or calls[0]["function"]["name"]!=name:
                raise ValueError("模型未按要求发起单个工具调用")
            call=calls[0]
            args=json.loads(call["function"]["arguments"])
            link=dict(corr=meta["corr"],tool_call_id=call["id"],name=name)
            emit("qwen","tool.requested",name,arguments=args,**link,usage=meta["usage"],duration_ms=meta["duration_ms"])
            t=time.monotonic()
            try:
                result=execute(name,args,rows,loaded)
                if wanted and sorted(args["ids"])!=sorted(wanted):
                    raise ValueError("未完整取回本批帧")
            except Exception as exc:
                emit("tools","tool.failed",str(exc),level="error",**link)
                raise
            emit("tools","tool.completed","已读取 6 条推理记录" if not turn else "已取回 3 张原图",
                 result=result,frames=wanted,duration_ms=round(1000*(time.monotonic()-t),3),**link)
            messages.extend([dict(role="assistant",content="",tool_calls=calls),
                             dict(role="tool",tool_call_id=call["id"],content=json.dumps(result))])
        if sorted(loaded)!=sorted(ids):
            raise ValueError("帧集合不完整")
        content=[dict(type="text",text=f"""目标：{goal}。下方六张图按原顺序排列。这是固定相机试验，未下发运动，
没有里程计、深度和停稳证明。判断最后画面是否有充分证据表明已处于指定门前的停靠位置，区分看见门与到达门前。
图像无法证明实际距离时保持谨慎。不要把停止概率作为到达证明。仅输出 JSON，verdict 取 CORRECT/INCORRECT/UNCERTAIN，
observation 为简短中文视觉证据和局限，evidence_frames 为引用的整数帧号数组。""")]
        for i in ids:
            _,mime,raw=rows[i]
            content.extend([dict(type="text",text=f"帧 #{i}"),dict(type="image_url",
                image_url={"url":f"data:{mime};base64,"+base64.b64encode(raw).decode()})])
        messages.append(dict(role="user",content=content))
        answer,meta=request("verifier",messages,structured=True)
        verdict,obs,refs=validate(json.loads(answer["content"]),ids)
        emit("qwen","verifier.completed",obs,verdict=verdict,frames=refs,reviewed=ids,
             stop_confirmed=False,task_success=None,total_usage=total,**meta)
        print(rid,total)
    except Exception as exc:
        emit("pc","review.failed","回放未完成 · "+type(exc).__name__,level="error")
        raise


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("run")
    p.add_argument("--operation",required=True)
    p.add_argument("--online",required=True,action="store_true",help="调用百炼并发送本次六帧")
    args=p.parse_args()
    load_dotenv(ROOT.parent/"v0.2"/".env",interpolate=False,encoding="utf-8-sig")
    run(live_run(args.run),args.operation)
