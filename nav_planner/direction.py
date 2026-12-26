"""Fixed-image traj5 contrast. No ROS, actuator, robot or Qwen connection."""
import argparse
from datetime import datetime, timezone
import json
import math
from threading import Event
from uuid import uuid4
import webbrowser

from nav_replay.events import Recording
from nav_replay.preview import start, stream_publisher
from nav_replay.report import export
from nav_replay.sources import ROOT
from .shadow import CONFIG, read_frames
from .traj5 import Traj5

ORDER = ("left","straight","right")


def config():
    return json.loads((CONFIG/"direction.json").read_text(encoding="utf8"))


def wrap(a):
    return (a + math.pi) % (2*math.pi) - math.pi


def project(point, pose):
    """Reference client body (forward, left, radians) to odom (x, y, radians)."""
    x,y,psi = point
    a = math.radians(pose["yaw"])
    c,s = math.cos(a),math.sin(a)
    return [pose["x"]+c*x-s*y,pose["y"]+s*x+c*y,wrap(a+psi)]


def interpretation(wp, cfg):
    """First decision only, back2front and router. Describe, never send."""
    distances = [math.hypot(x,y) for x,y,_ in wp]
    pure = max(distances)<cfg["turn_plan_m"]
    short = distances[0]<cfg["turn_d1_m"] and abs(wp[0][2])>=math.radians(cfg["turn_min_deg"])
    if pure or short:
        slot = 5 if pure else 1
        limit = math.radians(cfg["max_turn_deg"])
        quantum = math.radians(cfg["turn_quant_deg"])
        psi = max(-limit,min(limit,wp[slot-1][2]))
        n = max(1,min(round(abs(psi)/quantum),round(limit/quantum)))
        return dict(branch="pure_turn" if pure else "short_turn",slot=slot,
                    quantized_deg=(1 if psi>0 else -1)*n*cfg["turn_quant_deg"])
    for k in reversed(range(5)):
        if cfg["min_goal_m"] <= distances[k] <= cfg["goal_max_m"]:
            return dict(branch="goal",slot=k+1)
    return dict(branch="forward_fallback",slot=None)


def audit(result, pose, cfg):
    wp = result["waypoints"]
    world = [project(point,pose) for point in wp]
    origin = complex(pose["x"],pose["y"])
    a = math.radians(pose["yaw"])
    rotation = complex(math.cos(a),math.sin(a))
    polar, angle, inverse, heading = [],[],[],[]
    for i,((x,y,psi),(wx,wy,yaw)) in enumerate(zip(wp,world)):
        d,phi = result["d"][i],result["phi"][i]
        polar.append(math.hypot(x-d*math.cos(phi),y-d*math.sin(phi)))
        angle.append(abs(wrap(psi-result["psi"][i])))
        inverse.append(abs((complex(wx,wy)-origin)/rotation-complex(x,y)))
        heading.append(abs(wrap(yaw-a-psi)))
    return dict(world=world,client=interpretation(wp,cfg),
                polar_error_m=max(polar),psi_error_rad=max(angle),
                inverse_error_m=max(inverse),inverse_yaw_rad=max(heading))


def source(cfg):
    row,raw = list(read_frames(ROOT/"runs"/cfg["folder"],cfg["source_frame"]))[-1]
    if row["sha256"] != cfg["sha256"]:
        raise ValueError("固定帧摘要与第十一阶段不一致")
    return row,raw


def compare(run, client, cfg, row, raw, expected, journal, publish=None):
    frame = cfg["frame_id"]
    run.image(frame,raw,cfg["sha256"])
    operation = None

    def emit(who,kind,**payload):
        run.emit(who,kind,payload,mode="direction",stamp=datetime.now(timezone.utc).isoformat(),
                 task_id=run.run_id,operation_id=operation,correlation_id=operation)
        print(json.dumps(run.events[-1],ensure_ascii=False),file=journal,flush=True)
        if publish:
            publish(run)

    emit("archive","direction.input",frame_id=frame,pose=row["pose"],camera_stamp=row["camera_stamp"],
         reference=row["reference"],config=cfg,motion_sent=False)
    try:
        for trial,order in enumerate((ORDER,ORDER[::-1]),1):
            for name in order:
                operation = f"{trial}-{name}"
                text = cfg["instructions"][name]
                emit("pc","direction.preflight",trial=trial,name=name,expected=expected)
                settings = client.begin(text, expected=expected)
                emit("pc","direction.requested",trial=trial,name=name,instruction=text,
                     frame_id=frame,sha256=cfg["sha256"],reset=True,settings=settings)
                prediction = client.step(raw,geometry=True)
                expected = prediction["ts"]
                emit("traj5","direction.predicted",trial=trial,name=name,**prediction)
                emit("pc","direction.checked",trial=trial,name=name,**audit(prediction,row["pose"],cfg["client"]))
    except Exception as exc:
        emit("pc","direction.failed",error=f"{type(exc).__name__} · {exc}")
        raise
    operation = None
    emit("pc","direction.finished",motion_sent=False)


def restore(folder, cfg):
    run = Recording(folder.name)
    row,raw = source(cfg)
    with (folder/"events.jsonl").open(encoding="utf8") as f:
        for line in f:
            run.append(json.loads(line))
    if (not run.events or run.events[0]["type"]!="direction.input" or
            run.events[0]["payload"]["config"]!=cfg or run.events[0]["payload"]["pose"]!=row["pose"]
            or run.events[-1]["type"] not in ("direction.finished","direction.failed")):
        raise ValueError("记录不完整或固定输入已改变")
    run.image(cfg["frame_id"],raw,cfg["sha256"])
    return run


def main():
    parser = argparse.ArgumentParser(description="固定 B 组照片，真实 VLN 方向对照，无运动")
    parser.add_argument("--exclusive",action="store_true",help="确认独占，逐条清空历史")
    parser.add_argument("--expected-ts")
    parser.add_argument("--allow-upload",action="store_true",help="向独占实例发送同一帧六次")
    parser.add_argument("--serve",type=int)
    parser.add_argument("--open",action="store_true")
    parser.add_argument("--review")
    args = parser.parse_args()
    root = (ROOT/"runs/v0.6.1").resolve()
    cfg = config()
    if args.review:
        folder = (root/args.review).resolve()
        if folder.parent!=root or args.exclusive or args.allow_upload or args.expected_ts or args.serve or args.open:
            parser.error("仅传 --review 和本版本运行编号")
        print(export({"direction":restore(folder,cfg)}))
        return
    if not (args.allow_upload and args.exclusive and args.expected_ts):
        parser.error("请核实独占、上传权限和缓存时间戳")
    expected = None if args.expected_ts=="empty" else float(args.expected_ts)
    row,raw = source(cfg)
    run = Recording(uuid4().hex[:12])
    folder = root/run.run_id
    folder.mkdir(parents=True)
    print(folder,flush=True)
    server = start(args.serve) if args.serve else None
    publish = stream_publisher(server,"direction.html") if server else None
    if args.open and server:
        webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
    try:
        with (folder/"events.jsonl").open("x",encoding="utf8") as journal:
            compare(run,Traj5(),cfg,row,raw,expected,journal,publish)
    finally:
        if run.events:
            print(export({"direction":run},folder=folder),flush=True)
    if server:
        try:
            Event().wait()
        finally:
            server.shutdown()
            server.server_close()


if __name__=="__main__":
    main()

