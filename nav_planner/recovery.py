"""One endpoint decision. Only validated navigation or local simulated motion is permitted."""
from dataclasses import asdict
import json
import time
from uuid import uuid4

from nav_replay.events import redact
from .correction import check_correction
from .endpoint import EndCorrection
from .motion_tools import Limits, Pose, SimulatedMotion
from .qwen import ModelError
from .tools import schema, unique


def specs(limits):
    restart = schema("restart_navigation","用新的英文指令启动下一轮 VLN 路径推理，保留原门和门外停止要求",
                     instruction=180,reason=300)
    return [restart,*limits.specs()]


def route(call, current):
    args = json.loads(call.arguments,object_pairs_hook=unique)
    if (not isinstance(args,dict) or args.keys()!={"instruction","reason"} or
            not isinstance(args["reason"],str) or not 0<len(args["reason"].strip())<=300):
        raise ValueError("重新导航参数或理由无效")
    return check_correction(args["instruction"],current)


def feedback(loop, messages, images, reply, call, result):
    # A receipt explanation is informational. It cannot schedule any further operation.
    messages.extend([reply.message(),dict(role="tool",tool_call_id=call.id,
                     content=json.dumps(redact(result),ensure_ascii=False)),
                     dict(role="user",content=loop.cfg["recovery"]["feedback"])])
    start = time.monotonic()
    try:
        ack = loop.request(messages,"feedback",images)
        parsed = json.loads(ack.text,object_pairs_hook=unique)
        if ack.calls or not isinstance(parsed,dict) or not isinstance(parsed.get("reason"),str):
            raise ValueError("回执说明格式无效")
    except (ValueError,ModelError) as exc:
        loop.trace(loop.client.source,"feedback.failed",error=str(exc))
        return
    loop.trace(loop.client.source,"feedback.completed",result=parsed,usage=ack.usage,
               latency_ms=round((time.monotonic()-start)*1000))


def choose_recovery(loop, target, current, summary):
    frame = summary["frame_id"]
    if (target!="single" or frame!=loop.manager.frame or loop.manager.state!="correct"
            or loop.round!=1 or summary["verdict"] not in ("TOO_FAR","WRONG_TARGET")):
        raise ValueError("本次判定不允许纠错")
    cfg = loop.cfg["recovery"]
    limits = Limits(**cfg["limits"])
    p = loop.rows[frame]["pose"]
    pose = Pose(p["x"],p["y"],p["yaw"])
    context = dict(task_memory=loop.context("planner"),frame_id=frame,odom=asdict(pose))
    images = [("当前验收",frame),("同任务首帧，仅供比较",min(loop.rows))]
    parts = [dict(type="text",text=json.dumps(context,ensure_ascii=False))]
    for label,i in images:
        parts.extend([dict(type="text",text=f"{label} #{i}"),
                      dict(type="image_url",image_url=dict(url=loop.run.images[i]))])
    prompt = loop.cfg["context"]+"\n"+cfg["prompt"]
    messages = [dict(role="system",content=prompt),dict(role="user",content=parts)]
    loop.correlation = uuid4().hex
    loop.emit("pc","planner.requested",dict(prompt=prompt,context=context,frames=[i for _,i in images]))
    start = time.monotonic()
    try:
        reply = loop.request(messages,"planner",images,tools=specs(limits))
    except (ValueError,ModelError) as exc:
        loop.emit(loop.client.source,"planner.failed",dict(error=str(exc)))
        raise
    calls = list(reply.calls)
    selected = dict(choice=calls[0].name if len(calls)==1 else "multiple" if calls else "hold",
                    reason=reply.text)
    if len(calls)==1:
        try:
            raw = json.loads(calls[0].arguments,object_pairs_hook=unique)
            if isinstance(raw,dict):
                selected.update({k:raw[k] for k in ("reason","instruction","angle_deg","distance_m")
                                 if isinstance(raw.get(k),str) or type(raw.get(k)) in (float,int)
                                 and abs(raw[k])<float("inf")})
        except (ValueError,RecursionError):
            pass  # Log the response. Strict validation below rejects malformed arguments.
    loop.emit(loop.client.source,"planner.completed",dict(result=selected,message=reply.text,
              calls=[c.wire() for c in calls],usage=reply.usage,latency_ms=round((time.monotonic()-start)*1000)))
    if not calls:
        loop.emit("manager","correction.held",dict(reason=reply.text))
        return EndCorrection("held")
    for item in calls:
        loop.trace(loop.client.source,"tool.requested",name=item.name,arguments=item.arguments,tool_call_id=item.id)
    if len(calls)!=1:
        for item in calls:
            loop.trace("manager","tool.failed",name=item.name,tool_call_id=item.id,error="拒绝多动作批次")
        raise ValueError("每次纠错只允许一个动作，未执行")
    call = calls[0]
    link = dict(tool_call_id=call.id,name=call.name)
    try:
        if call.name=="restart_navigation":
            text = route(call,current)
        else:
            command = limits.parse(call)
    except (ValueError,RecursionError) as exc:
        loop.trace("manager","tool.failed",**link,error=str(exc))
        raise ValueError("纠错工具参数校验失败，未执行") from exc
    if call.name=="restart_navigation":
        loop.trace("manager","tool.started",**link)
        loop.trace("manager","correction.checked",passed=True,previous=current,instruction=text)
        result = dict(status="queued",instruction=text,motion_sent=False)
        loop.trace("manager","tool.completed",**link,result=result)
        feedback(loop,messages,images,reply,call,result)
        return text

    parent = loop.operation
    loop.operation = f"{loop.task}-motion-1"
    loop.emit("manager","motion.requested",dict(parent_operation=parent,frame_id=frame,simulation=True,
                                               command=asdict(command),**link))
    loop.trace("manager","tool.started",**link)
    result = SimulatedMotion(pose,limits).execute(loop.operation,command)
    loop.emit("simulator","motion.completed",dict(result=result,**link))
    loop.trace("simulator","tool.completed",**link,result=result)
    loop.emit("mock_robot","motion.stopped",dict(simulation=True,new_observation=False,motion_sent=False))
    feedback(loop,messages,images,reply,call,result)
    return EndCorrection("stopped" if command.name=="stop_motion" else "awaiting_observation")

