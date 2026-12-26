"""Stages 10–11. Real Qwen + traj5 on ordered captures, simulated stop, no motion path."""
import argparse
import base64
from dataclasses import asdict
import http.client
import json
from threading import Event
from uuid import uuid4
import webbrowser

from nav_replay.events import Recording
from nav_replay.motion import estimate
from nav_replay.preview import start, stream_publisher
from nav_replay.report import export
from nav_replay.review import restore_loop
from nav_replay.sources import ROOT
from .endpoint import Stop
from .correction import check_correction, correction_evidence
from .qwen import Qwen
from .recovery import choose_recovery
from .retrieval import RetrievalEndpoint
from .shadow import CONFIG, read_frames
from .traj5 import Traj5, exchange, stamp


def configuration(free_correction=False, motion_choice=False):
    cfg = {}
    for name in ("visual_endpoint", "memory", "retrieval", "loop"):
        cfg.update(json.loads((CONFIG / (name+".json")).read_text(encoding="utf8")))
    for key in ("retrieve", "verify"):
        cfg[key] = cfg[key].replace("模拟导航", "真实 VLN 归档推理")
    if motion_choice:
        cfg["recovery"] = json.loads((CONFIG/"recovery.json").read_text(encoding="utf8"))
    elif free_correction:
        cfg["free_correction"] = json.loads((CONFIG/"correction.json").read_text(encoding="utf8"))["prompt"]
    return cfg


def captures(cases, root):
    archive = Recording("go2-stage10")
    for case in cases:
        group = []
        for row, jpeg in read_frames(root/case["folder"], case["count"]):
            frame = len(archive.images)+1
            archive.image(frame, jpeg, row["sha256"])
            data = dict(row, frame_id=frame, folder=case["folder"])
            archive.emit("archive", "frame", data)
            group.append(data)
        estimate(group)
    return archive


class Loop(RetrievalEndpoint):
    event_mode = "traj5_replay"

    def __init__(self, client, archive, journal, cfg, vln, expected, publish=None):
        super().__init__(client, archive, journal, cfg, publish)
        self.vln, self.expected = vln, expected
        self.all_rows = self.rows
        self.invalid = False

    def context(self, phase):
        packet = super().context(phase)
        packet.update(simulation=True, vln="real_traj5", motion_sent=False, stop_simulated=True)
        if phase == "planner" and (self.cfg.get("free_correction") or self.cfg.get("recovery")):
            packet["comparison"] = correction_evidence(self.rows, self.manager.frame)
        return packet

    def emit(self, source, kind, payload, operation=None):
        if kind == "experiment.started" and self.cfg.get("free_correction"):
            payload = dict(payload, correction_mode="visual_free")
        if kind == "experiment.started" and self.cfg.get("recovery"):
            payload = dict(payload,correction_mode="motion_choice",motion_sent=False,
                           limits=self.cfg["recovery"]["limits"])
        super().emit(source,kind,payload,operation)

    def correction_instruction(self, target, current, summary):
        if self.cfg.get("recovery"):
            return choose_recovery(self,target,current,summary)
        if not self.cfg.get("free_correction"):
            return super().correction_instruction(target,current,summary)
        frame = summary["frame_id"]
        if target != "single" or frame != self.manager.frame:
            raise ValueError("自主纠错仅支持当前单扇木门任务的最新验收帧")
        images = [("当前验收照片",frame),("本任务首帧，仅供历史对比",min(self.rows))]
        answer = self.ask("planner",self.cfg["free_correction"],{},images)
        try:
            text = check_correction(answer.get("instruction"),current)
        except ValueError as exc:
            self.trace("manager","correction.checked",passed=False,previous=current,error=str(exc))
            raise
        self.trace("manager","correction.checked",passed=True,previous=current,instruction=text)
        return text

    def photo(self, frame, kind):
        row = self.rows[frame]
        self.run.images[frame] = self.archive.images[frame]
        self.trace("archive",kind,frame_id=frame,source_frame=row["id"],folder=row["folder"],
                   sha256=row["sha256"],camera_stamp=row["camera_stamp"],pose=row["pose"])

    def navigate(self, text, first):
        if self.invalid:
            raise ValueError("上轮服务状态未确认，禁止重置")
        self.round += 1
        self.operation = f"{self.task}-op{self.round}"
        self.correlation = uuid4().hex
        self.emit("manager","navigation.requested",dict(instruction=text, motion_sent=False))
        self.invalid = True
        try:
            cfg = self.vln.begin(text, expected=self.expected)
            self.emit("traj5","navigation.started",dict(status="inference_only",instruction=text,config=cfg))
            for frame in range(first, max(self.rows)+1):
                self.correlation = uuid4().hex
                self.photo(frame, "navigation.input")
                self.trace("pc","navigation.sent",frame_id=frame, instruction=text,reset=frame==first)
                raw = base64.b64decode(self.run.images[frame].split(",")[1], validate=True)
                result = self.vln.step(raw)
                self.expected = result["ts"]
                self.emit("traj5","navigation.prediction",dict(frame_id=frame, **result))
                if result["stop_candidate"]:
                    break
            else:
                self.invalid = False
                raise ValueError("回放结束，VLN 未给出连续停止建议，禁止验收")
        except (OSError, http.client.HTTPException) as exc:
            raise ValueError(f"VLN 通信异常，禁止自动重发 · {type(exc).__name__}") from exc
        self.invalid = False
        self.emit("traj5","navigation.completed",dict(status="stop_candidate",simulation=False,
                                                     motion_sent=False,frame_id=frame))
        marker = frame+1
        if marker+1 > max(self.rows):
            raise ValueError("没有足够的后续帧模拟停稳和验收")
        self.photo(marker, "navigation.marker")
        motion = estimate([self.rows[frame], self.rows[marker]])
        ok = motion.motion=="STILL" and abs(motion.yaw_change_deg)<=3
        stop = Stop(self.operation, self.rows[marker]["camera_stamp"], ok)
        self.emit("mock_robot","robot.stopped" if ok else "robot.stop_unconfirmed",
                  dict(simulation=True,marker=marker,stamp=stop.stamp,motion=asdict(motion)))
        if not ok:
            raise ValueError("模拟停稳未确认")
        return stop, marker+1

    def scenario(self, case):
        # The parent creates the task and dispatches planning, verification and one retry.
        self.rows = {i:r for i,r in self.all_rows.items() if r["folder"]==case["folder"]}
        return super().scenario(dict(case,frames=(None,None)))

    def next_observation(self, stop, frame, current, previous):
        first = previous+1 if previous else min(self.rows)
        if first > max(self.rows):
            raise ValueError("归档已用完，不能重复使用旧证据")
        if stop is None:
            return self.navigate(current, first)
        self.emit("manager","evidence.requested",dict(reason="保持原操作，追加一张较新的照片"))
        return stop, first

    def initial_instruction(self, target, goal):
        if self.invalid:
            raise ValueError("前一组推理服务状态未确认，暂停后续请求")
        return super().initial_instruction(target,goal)


def main():
    parser = argparse.ArgumentParser(description="真实千问和独占 VLN，模拟停稳，无运动")
    parser.add_argument("--online",action="store_true",help="启用付费千问")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--free-correction",action="store_true",help="第十一阶段，按图像与相对运动自主生成纠错指令")
    modes.add_argument("--motion-choice",action="store_true",help="第十四阶段，终点验收后选择重导航或模拟微调")
    parser.add_argument("--case", choices=("A","B"),help="仅启动指定组，保留完整归档帧号")
    parser.add_argument("--allow-upload",action="store_true",help="允许发送归档实拍和相对运动")
    parser.add_argument("--exclusive",action="store_true",help="确认独占，可重置推理历史")
    parser.add_argument("--expected-ts",help="核实的缓存时间戳或 empty")
    parser.add_argument("--serve",type=int)
    parser.add_argument("--open",action="store_true")
    parser.add_argument("--review",nargs="+",help="仅从日志和同步归档重建离线报告")
    args = parser.parse_args()
    cfg = configuration(args.free_correction,args.motion_choice)
    if args.review:
        if args.online or args.allow_upload or args.exclusive or args.expected_ts or args.serve or args.open or args.case:
            parser.error("离线复盘请只传入 --review 和运行编号")
        root = (ROOT/"runs/v0.6.1").resolve()
        paths = [(root/key/"events.jsonl").resolve() for key in args.review]
        if any(path.parent.parent != root for path in paths):
            parser.error("仅支持本版本的运行目录")
        archive = captures(cfg["cases"],ROOT/"runs")
        reports = {}
        modes = set()
        for path in paths:
            run = restore_loop(path,archive)["endpoint"]
            modes.add(run.events[0]["payload"].get("correction_mode"))
            if run.run_id in reports or len(modes)>1:
                parser.error("请选择不同运行编号且纠错模式一致的记录")
            reports[run.run_id] = run
        print(export(reports))
        return 0
    if not (args.online and args.allow_upload and args.exclusive and args.expected_ts):
        parser.error("需显式开启付费请求、图像上传、独占推理并核实缓存")
    archive = captures(cfg["cases"],ROOT/"runs")
    if args.case:
        cfg["cases"] = [cfg["cases"]["AB".index(args.case)]]
    expected = None if args.expected_ts=="empty" else float(args.expected_ts)
    if stamp(exchange("/frame")) != expected:
        parser.error("缓存已变化，请核实服务器独占状态")
    api = json.loads((CONFIG/"planner.json").read_text(encoding="utf8"))
    folder = ROOT/"runs/v0.6.1"/uuid4().hex[:12]
    folder.mkdir(parents=True)
    print(folder,flush=True)
    server = start(args.serve) if args.serve else None
    publish = stream_publisher(server,"memory.html") if server else None
    if server and args.open:
        webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
    with (folder/"events.jsonl").open("x",encoding="utf8") as journal:
        experiment = Loop(Qwen(api["model"],api["timeout"]),archive,journal,cfg,Traj5(),expected,publish)
        results = experiment.play()
    print(results, export({"endpoint":experiment.run},folder=folder),flush=True)
    if server:
        try:
            Event().wait()
        finally:
            server.shutdown()
            server.server_close()
    return int("blocked" in results)


if __name__ == "__main__":
    raise SystemExit(main())

