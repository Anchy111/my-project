"""Verify the archived run, optionally review only information up to the first stop."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import mean
from sequence import ROOT
from experiment import ask, load_dotenv


def verify(folder):
    events=[json.loads(x) for x in (folder/"events.jsonl").read_text(encoding="utf8").splitlines()]
    rows=[e["payload"] for e in events if e["type"]=="navigation.progress"]
    if len(rows)!=41 or events[-1]["type"]!="navigation.completed":
        raise ValueError("未完成的序列")
    hits,first,last=0,None,0
    for i,r in enumerate(rows,1):
        if r["frame_id"]!=i or r["reset"]!=(i==1) or r["ts"]<=last or r["image"]!=f"{i:03}.jpg":
            raise ValueError("帧顺序、重置或时间戳异常")
        if hashlib.sha256((folder/r["image"]).read_bytes()).hexdigest()!=r["sha256"]:
            raise ValueError("图像校验失败")
        last=r["ts"]
        hits=hits+1 if r["raw"]["stop_prob"]>=.5 else 0
        if hits>=2 and first is None:
            first=i
        if (hits,first)!=(r["hits"],r["first_stop"]):
            raise ValueError("停止记录不匹配")
    return events[0]["payload"],rows,first


def audit(folder,meta,rows,first):
    if first is None:
        raise ValueError("未触发停止")
    ids=[r["frame_id"] for r in rows[:first] if r["baseline"]]
    if first not in ids:
        ids.append(first)
    history=[(r["frame_id"],r["raw"]["mode"],round(r["raw"]["stop_prob"],4),
              round(math.degrees(r["raw"]["waypoints"][-1][2]),1)) for r in rows[:first]]
    prompt=f"""只读复核在第{first}帧的模拟停止。目标：{meta['goal']} 指令：{meta['instruction']}
这是真实相机历史图回放，无运动执行、无里程计或深度，不能断言已停稳或距离。VLN 连续两帧停止概率>=0.5时触发。
数据为[帧号,模式0直行1左转2右转,停止概率,末点相对角度(度，左正右负)]：{history}
请凭图像判断当前是否有足够证据支持在门前停下，区分门可见和位置正确，不用概率代替视觉证据。
返回JSON：verdict 为 SUPPORTED/UNCERTAIN/UNSUPPORTED，observation 和 limitations 为简短中文，列出 evidence_frames。"""
    return ask(prompt,folder,ids)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("folder",type=Path)
    p.add_argument("--qwen",action="store_true")
    args=p.parse_args()
    meta,rows,first=verify(args.folder)
    print("stop",first,"mean ms",mean(r["raw"]["infer_time_ms"] for r in rows))
    for r in rows:
        if r["baseline"] or r["frame_id"]==21:
            print(r["frame_id"],[(d["mode"],round(d["stop_prob"]*100,4),round(math.degrees(d["waypoints"][-1][2]),1)) for d in [r["baseline"],r["raw"]] if d])
    if args.qwen:
        load_dotenv(ROOT.parent/"v0.2"/".env",interpolate=False,encoding="utf-8-sig")
        path=args.folder/"audit.json"
        if path.exists():
            raise SystemExit("已存在复核结果，不重复发送")
        result=audit(args.folder,meta,rows,first)
        path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        print(result)
