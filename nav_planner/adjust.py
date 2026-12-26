"""Stage 13. Independent motion-tool trials on a fixed archive, never actuating hardware."""
import argparse
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
import http.client
import json
import math
from threading import Event
from uuid import uuid4
import webbrowser

from nav_replay.events import Recording, redact
from nav_replay.motion import estimate
from nav_replay.preview import start, stream_publisher
from nav_replay.report import export
from nav_replay.sources import ROOT
from .motion_tools import Pose, Limits, SimulatedMotion
from .qwen import Qwen, ModelError
from .shadow import CONFIG, read_frames
from .task_memory import TaskMemory
from .traj5 import Traj5


def configuration():
    return json.loads((CONFIG/"adjust.json").read_text(encoding="utf8"))


def source(cfg):
    data = list(read_frames(ROOT/"runs"/cfg["folder"],cfg["source_frame"]))
    rows = [dict(row,frame_id=row["id"]) for row,_ in data]
    change = estimate(rows)
    p = rows[-1]["pose"]
    pose = Pose(p["x"],p["y"],p["yaw"])
    delta = dict(forward_m=change.forward_m,left_m=change.left_m,yaw_change_deg=change.yaw_change_deg)
    return pose,delta,data[-1][1]


class AdjustmentTrial:
    def __init__(self, run, cfg, client, vln, journal, publish=None):
        self.run,self.cfg,self.client,self.vln = run,cfg,client,vln
        self.limits = Limits(**cfg["limits"])
        self.journal,self.publish = journal,publish
        self.task = self.operation = self.correlation = None

    def emit(self, source, kind, **data):
        self.run.emit(source,kind,data,mode="motion_trial",stamp=datetime.now(timezone.utc).isoformat(),
                      task_id=self.task,operation_id=self.operation,correlation_id=self.correlation,
                      round_id=1 if self.task else None)
        print(json.dumps(self.run.events[-1],ensure_ascii=False),file=self.journal,flush=True)
        if self.publish:
            self.publish(self.run)

    def remember(self, kind, data):
        event = self.run.events[-1]
        item = self.memory.save(kind,data,source=event["source"],seq=event["sequence"],
                                round_id=1,operation=self.operation)
        self.emit("memory","memory.saved",item=item)

    def ask(self, messages, phase):
        self.correlation = uuid4().hex
        frame = self.cfg["frame_id"]

        def audit(body):
            copy = deepcopy(body)
            photo = copy["messages"][1]["content"][1]["image_url"]
            if photo["url"]!=self.run.images[frame]:
                raise ValueError("请求图片与归档不一致")
            photo["url"] = dict(frame_id=frame,sha256=self.cfg["sha256"])
            self.emit("pc","model.prepared",body=copy,phase=phase)

        tools = self.limits.specs() if phase=="decision" else None
        reply = self.client.chat(messages,tools=tools,before_send=audit)
        self.emit(self.client.source,"model.completed",phase=phase,message=reply.message(),usage=reply.usage)
        return reply

    def choose(self, pose, delta, prediction):
        frame = self.cfg["frame_id"]
        packet = dict(goal=self.cfg["goal"],simulation=True,odom=asdict(pose),
                      change_from_first=delta,trajectory=None)
        if prediction:
            packet["trajectory"] = [dict(x_m=x,y_m=y,yaw_deg=math.degrees(a))
                                    for x,y,a in prediction["waypoints"]]
            packet["stop_probability"] = prediction["stop_prob"]
        messages = [dict(role="system",content=self.cfg["prompt"]),
                    dict(role="user",content=[dict(type="text",text=json.dumps(packet,ensure_ascii=False)),
                         dict(type="image_url",image_url=dict(url=self.run.images[frame]))])]
        reply = self.ask(messages,"decision")
        if not reply.calls:
            self.remember("no_call",dict(text=reply.text))
            return "no_call"
        messages.append(reply.message())
        self.operation = uuid4().hex
        executor = SimulatedMotion(pose,self.limits)
        status = "rejected"
        for call in reply.calls:
            link = dict(tool_call_id=call.id,name=call.name)
            self.emit(self.client.source,"tool.requested",**link,arguments=call.arguments)
            try:
                if len(reply.calls)!=1:
                    raise ValueError("一次决策包含多个动作，整批未执行")
                command = self.limits.parse(call)
                self.emit("manager","tool.started",**link,command=asdict(command))
                result = executor.execute(self.operation,command)
            except ValueError as exc:
                result = dict(error=str(exc),motion_sent=False,simulation=True)
                self.emit("simulator","tool.failed",**link,**result)
            else:
                self.emit("simulator","tool.completed",**link,result=result)
                status = "stop" if call.name=="stop_motion" else "adjusted"
            self.remember("motion",dict(name=call.name,arguments=call.arguments,result=result))
            messages.append(dict(role="tool",tool_call_id=call.id,content=json.dumps(redact(result),ensure_ascii=False)))
        messages.append(dict(role="user",content=self.cfg["finish"]))
        summary = self.ask(messages,"feedback")
        if summary.calls:
            raise ModelError("反馈阶段禁止再次执行运动工具")
        return status

    def play(self, pose, delta, jpeg, expected):
        frame = self.cfg["frame_id"]
        self.run.image(frame,jpeg,self.cfg["sha256"])
        self.emit("archive","adjust.input",frame_id=frame,config=self.cfg,pose=asdict(pose),delta=delta,
                  model=self.client.model,motion_sent=False)
        statuses = []
        for idx,case in enumerate(self.cfg["cases"],1):
            self.task = f"{self.run.run_id}-{idx}"
            self.operation = self.correlation = None
            self.memory = TaskMemory(self.task)
            self.emit("manager","task.started",**case,frame_id=frame)
            prediction = None
            if case["instruction"]:
                self.operation = self.correlation = uuid4().hex
                try:
                    self.emit("pc","navigation.requested",instruction=case["instruction"],reset=True,
                              frame_id=frame,sha256=self.cfg["sha256"])
                    self.vln.begin(case["instruction"],expected=expected)
                    prediction = self.vln.step(jpeg)
                    expected = prediction["ts"]
                    self.emit("traj5","navigation.prediction",**prediction)
                    self.remember("prediction",prediction)
                except (ValueError,KeyError,TypeError,OSError,http.client.HTTPException) as exc:
                    self.emit("pc","system.error",error=f"VLN · {type(exc).__name__} · {exc}")
                    self.emit("manager","task.ended",status="blocked")
                    statuses.append("blocked")
                    break
            self.operation = self.correlation = None
            try:
                status = self.choose(pose,delta,prediction)
            except (ModelError,ValueError) as exc:
                self.emit("pc","system.error",error=str(exc))
                status = "blocked"
            self.emit("manager","task.ended",status=status)
            statuses.append(status)
        self.task = self.operation = self.correlation = None
        self.emit("pc","adjust.finished",statuses=statuses,motion_sent=False)
        return statuses


def restore(folder):
    run = Recording(folder.name)
    with (folder/"events.jsonl").open(encoding="utf8") as f:
        for line in f:
            e = json.loads(line)
            if e["mode"]!="motion_trial":
                raise ValueError("不是模拟微调记录")
            run.append(e)
    if not run.events or run.events[0]["type"]!="adjust.input" or run.events[-1]["type"]!="adjust.finished":
        raise ValueError("实验记录不完整")
    cfg = configuration()
    initial = run.events[0]["payload"]
    pose,delta,jpeg = source(cfg)
    if (initial["config"]["sha256"]!=cfg["sha256"] or initial["pose"]!=asdict(pose)
            or initial["delta"]!=delta or initial["frame_id"]!=cfg["frame_id"]):
        raise ValueError("原始照片或里程计不匹配")
    run.image(cfg["frame_id"],jpeg,cfg["sha256"])
    return run


def main():
    p = argparse.ArgumentParser(description="独立微调演练，真实千问和 VLN，仅模拟位姿变化")
    p.add_argument("--review")
    p.add_argument("--online",action="store_true")
    p.add_argument("--allow-upload",action="store_true")
    p.add_argument("--exclusive",action="store_true")
    p.add_argument("--expected-ts")
    p.add_argument("--serve",type=int)
    p.add_argument("--open",action="store_true")
    args = p.parse_args()
    root = (ROOT/"runs/v0.6.1").resolve()
    if args.review:
        folder = (root/args.review).resolve()
        if folder.parent!=root or args.online or args.allow_upload or args.exclusive or args.expected_ts or args.serve or args.open:
            p.error("仅传 --review 和本版运行编号")
        print(export({"adjust":restore(folder)}))
        return 0
    if not (args.online and args.allow_upload and args.exclusive and args.expected_ts):
        p.error("请明确允许付费调用和图片上传，并核对独占状态和缓存时间")
    cfg = configuration()
    pose,delta,jpeg = source(cfg)
    expected = None if args.expected_ts=="empty" else float(args.expected_ts)
    api = json.loads((CONFIG/"planner.json").read_text(encoding="utf8"))
    run = Recording(uuid4().hex[:12])
    folder = root/run.run_id
    folder.mkdir(parents=True)
    print(folder,flush=True)
    server = start(args.serve) if args.serve else None
    publish = stream_publisher(server,"adjust.html") if server else None
    if args.open and server:
        webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
    with (folder/"events.jsonl").open("x",encoding="utf8") as journal:
        trial = AdjustmentTrial(run,cfg,Qwen(api["model"],api["timeout"]),Traj5(),journal,publish)
        statuses = trial.play(pose,delta,jpeg,expected)
    print(statuses,export({"adjust":run},folder=folder),flush=True)
    if server:
        try:
            Event().wait()
        finally:
            server.shutdown()
            server.server_close()
    return int(any(s in ("blocked","rejected") for s in statuses))


if __name__=="__main__":
    raise SystemExit(main())

