"""Stage 17. Supervised short legs from live traj5 decisions, no open-ended navigation."""

import argparse
import base64
from copy import deepcopy
import json
import math
from pathlib import Path
import signal
from threading import Event, Thread
from uuid import uuid4

from nav_replay.preview import start, stream_publisher
from nav_replay.report import export
from nav_replay.sources import ROOT
from .go2_adapter import Walk, session
from .live_endpoint import LiveEndpoint, available, config
from .qwen import Qwen
from .task_memory import TaskManager
from .traj5 import STOP_THRESHOLD, Traj5, exchange, stamp


def leg(prediction, remaining):
    if prediction["stop_candidate"] or not 0 <= prediction["stop_prob"] <= STOP_THRESHOLD:
        raise ValueError("停止建议未解除")
    for index, (x, y, heading) in enumerate(prediction["waypoints"], 1):
        length = math.hypot(x, y)
        if length < 0.12:
            if abs(heading) > math.radians(15):
                raise ValueError("短点要求先转向，拒绝直行替代")
            continue
        angle = math.degrees(math.atan2(y, x))
        if not (x > 0 and abs(angle) <= 12 and abs(heading) <= math.radians(25)):
            raise ValueError("首个可行距离的轨迹点偏离直道")
        if length >= min(0.25, remaining):
            return Walk(min(length, 0.30, remaining), angle), index
    raise ValueError("轨迹过短，不以固定前进替代")


class WalkTask(LiveEndpoint):
    event_mode = "walk"

    def __init__(self, folder, client, vln, expected, dispatch, publish, cancel, armed=False):
        super().__init__(folder, client, vln, expected, dispatch, (-15, 15) if armed else (), publish)
        self.cfg.update(config("walk"))
        self.cancel = cancel
        self.armed = armed
        self.manager = TaskManager(
            folder.name, live_angles=self.angles, walk_budget=0.60 if armed else 0
        )
        self.nav_receipt = {}
        self.travel = None

    def check_cancel(self):
        if self.cancel.is_set():
            raise ValueError("任务已取消")

    def step(self, kind, source="manager", **data):
        if kind not in ("task.cancelled","system.error","task.state_changed"):
            self.check_cancel()
        if kind == "task.started":
            data.update(walk=True, armed=self.armed, budget_m=self.manager.remaining)
        super().step(kind, source, **data)

    def recovery_tools(self):
        options = available(self.angles)
        options[0]["function"]["description"] = "校验英文目标后调用真实 VLN 并执行剩余额度内的一段"
        return options if self.manager.remaining >= 0.12 else options[1:]

    def sample(self, purpose, command=None, baseline=None):
        self.check_cancel()
        if command and not self.armed:
            raise ValueError("只读任务禁止发运动命令")
        result = super().sample(purpose, command, baseline)
        self.check_cancel()
        return result

    def predict(self, row, text):
        self.check_cancel()
        self.corr = uuid4().hex
        i = row["frame_id"]
        self.emit("pc", "navigation.input", dict(frame_id=i, instruction=text))
        result = self.vln.step(base64.b64decode(self.run.images[i].split(",")[1], validate=True))
        self.expected = result["ts"]
        self.step("navigation.prediction", "traj5", frame_id=i, **result)
        return result

    def inspect(self, row, prediction, space, reason):
        self.emit("manager", "walk.inhibited", dict(reason=reason))
        packet = dict(
            goal=self.cfg["goal"],
            lidar=space,
            prediction=prediction,
            pose=row["pose"],
            frame_id=row["frame_id"],
            motion_sent=False,
        )
        content = [
            dict(type="text", text=json.dumps(packet, ensure_ascii=False)),
            dict(type="image_url", image_url=dict(url=self.run.images[row["frame_id"]])),
        ]
        messages = [dict(role="system", content=self.cfg["inspect"]), dict(role="user", content=content)]

        def audit(body):
            data = deepcopy(body)
            data["messages"][1]["content"][1]["image_url"] = dict(
                frame_id=row["frame_id"], sha256=row["sha256"]
            )
            self.emit("pc", "inspection.requested", dict(body=data))

        self.check_cancel()
        self.corr = uuid4().hex
        reply = self.client.chat(messages, structured=True, before_send=audit)
        self.check_cancel()
        self.emit(
            self.client.source,
            "inspection.completed",
            dict(result=json.loads(reply.text), usage=reply.usage),
        )
        raise ValueError(reason)

    def navigate(self, text):
        self.travel = None
        self.step("instruction.validated", instruction=text)
        self.op, self.corr = uuid4().hex, uuid4().hex
        self.step("navigation.requested", instruction=text, motion_sent=False)
        cfg = self.vln.begin(text, expected=self.expected)
        self.step(
            "navigation.started",
            "traj5",
            instruction=text,
            status="bounded" if self.armed else "inspect",
            config=cfg,
        )
        pair, events = self.sample("导航起点")
        predictions = [self.predict(r, text) for r in pair]
        prediction = predictions[-1]
        space = events["lidar.checked"]
        row = pair[-1]
        if not space["clear"]:
            self.inspect(row, prediction, space, "雷达检测到近距障碍，禁止下发运动")
        if not self.armed:
            self.inspect(row, prediction, space, "只读现场检查结束，未开放运动")
        if not prediction["stop_candidate"] and any(p["stop_prob"] > STOP_THRESHOLD for p in predictions):
            self.emit("manager", "navigation.hold", dict(reason="停止概率跨过阈值，保持静止并追加两帧"))
            pair, events = self.sample("停止建议复核")
            row = pair[-1]
            space = events["lidar.checked"]
            if not space["clear"]:
                raise ValueError("复核期间发现障碍，禁止运动")
            predictions = []
            for frame in pair:
                prediction = self.predict(frame, text)
                predictions.append(prediction)
                if prediction["stop_candidate"]:
                    break
        if prediction["stop_candidate"]:
            pair, events = self.sample("停止建议后复拍")
            status = "stop_candidate"
            moved = False
        else:
            if any(p["stop_prob"] > STOP_THRESHOLD for p in predictions):
                raise ValueError("停止建议不一致，保持静止")
            command, slot = leg(prediction, self.manager.remaining)
            required = 0.65 + command.distance
            point = space["nearest_xyz"]
            self.emit(
                "pc",
                "walk.planned",
                dict(
                    slot=slot,
                    distance=command.distance,
                    bearing=command.bearing,
                    required_m=required,
                    remaining=self.manager.remaining,
                ),
            )
            if point and point[0] <= required:
                self.inspect(row, prediction, space, "行走段及停车余量内存在障碍")
            self.step(
                "walk.requested",
                distance=command.distance,
                bearing=command.bearing,
                frame_id=row["frame_id"],
            )
            pair, events = self.sample("短程导航", command, row)
            d = events["service.finished"]["delta"]
            measured = math.hypot(d["forward"], d["left"])
            if not (
                d["forward"] > 0.04
                and measured <= command.distance + 0.08
                and abs(d["left"]) < 0.11
                and abs(d["turn"]) < 12
            ):
                raise ValueError("实测位移与短段不一致，停止后续动作")
            self.step(
                "walk.finished",
                "go2",
                settled=True,
                delta=d,
                measured=measured,
                stamp=events["motion.settled"]["stamp"],
                frame_id=pair[-1]["frame_id"],
                camera_stamp=pair[-1]["camera_stamp"],
            )
            self.travel = d
            status = "segment_limit"
            moved = True
            self.predict(pair[-1], text)
            pair, events = self.sample("段末停稳复核")
            if self.predict(pair[0], text)["stop_candidate"]:
                status = "stop_candidate"
        if not events["lidar.checked"]["clear"]:
            raise ValueError("段末净空不足，禁止再次运动")
        self.nav_receipt = dict(status=status, motion_sent=moved, remaining=self.manager.remaining)
        self.step(
            "navigation.completed", simulation=False, frame_id=pair[-1]["frame_id"], **self.nav_receipt
        )
        self.step(
            "robot.stopped",
            "go2",
            simulation=False,
            marker=pair[0]["frame_id"],
            delta=events["service.finished"]["delta"],
        )
        return pair[-1]

    def verify(self, row, delta=None):
        return super().verify(row, self.travel if delta is None else delta)


def main():
    parser = argparse.ArgumentParser()
    for flag in ("online", "exclusive", "allow-upload"):
        parser.add_argument("--" + flag, action="store_true", required=True)
    parser.add_argument("--device", type=Path, required=True)
    parser.add_argument("--expected-ts", required=True)
    parser.add_argument("--port", type=int, default=5848)
    parser.add_argument("--allow-walk", action="store_true")
    args = parser.parse_args()
    expected = None if args.expected_ts == "empty" else float(args.expected_ts)
    if stamp(exchange("/frame")) != expected:
        parser.error("独占缓存已变化")
    api = config("planner")
    folder = ROOT / "runs/v0.6.1" / uuid4().hex[:12]
    folder.mkdir(parents=True)
    print(folder, flush=True)
    server = start(args.port)
    publish = stream_publisher(server, "live_endpoint.html")
    cancel, done = Event(), Event()

    def monitor():
        while not done.wait(0.05):
            if (folder / "CANCEL").exists():
                cancel.set()
                return

    old = signal.signal(signal.SIGINT, lambda *_: cancel.set())
    Thread(target=monitor, daemon=True).start()
    try:
        with session(args.device, cancel=cancel, lidar=True) as dispatch:
            task = WalkTask(
                folder,
                Qwen(api["model"], api["timeout"]),
                Traj5(),
                expected,
                dispatch,
                publish,
                cancel,
                args.allow_walk,
            )
            task.play()
    finally:
        done.set()
        signal.signal(signal.SIGINT, old)
    print(export({"live_endpoint": task.run}, folder=folder), flush=True)
    Event().wait()


if __name__ == "__main__":
    main()
