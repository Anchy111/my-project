"""One operation per SSH channel. No persistent daemon or listening socket."""

import base64
from dataclasses import dataclass
from contextlib import contextmanager
import getpass
import json
from pathlib import Path
import shlex
from threading import Event, Thread

from nav_replay.sources import ROOT
from .motion_tools import Limits


@dataclass(frozen=True)
class Walk:
    distance: float
    bearing: float

    def __post_init__(self):
        if not (0.12 <= self.distance <= 0.30 and abs(self.bearing) <= 12):
            raise ValueError("短段距离或方向超出许可范围")


def action_for(command):
    if command is None:
        return "probe"
    if isinstance(command, Walk):
        return "walk"
    Limits(15, 0.01).validate(command)
    if command.name != "turn_relative" or command.amount not in (8, 15, -15):
        raise ValueError("仅允许左转 8° 或左右转 15°")
    if command.amount == -15:
        return "right15"
    return f"left{int(command.amount)}"


@contextmanager
def session(device, *, cancel=None, lidar=False):
    import paramiko

    user, ip = json.loads(device.read_text(encoding="utf8"))["ssh"].split("@")
    src = ROOT / "versions/v0.6.1/go2_service.py"
    encoded = base64.b64encode(src.read_bytes()).decode()
    script = f"import base64;exec(compile(base64.b64decode('{encoded}'),'go2_service.py','exec'))"
    env = (
        "source ~/wxj/dog_env.sh </dev/null >&2 && "
        "export CYCLONEDDS_URI=file://$HOME/wxj/go2lidar_planner/cyclonedds_eth0.xml && "
    )
    with paramiko.SSHClient() as client:
        client.load_system_host_keys(str(Path.home() / ".ssh/known_hosts"))
        client.connect(
            ip,
            username=user,
            password=getpass.getpass(),
            timeout=6,
            look_for_keys=False,
            allow_agent=False,
        )

        def dispatch(command, receive, baseline=None):
            action = action_for(command)
            if cancel and cancel.is_set():
                raise ValueError("任务已取消")
            if isinstance(command, Walk) and baseline is None:
                raise ValueError("行走缺少决策帧")
            if lidar and action == "probe":
                action = "survey"
            if baseline is not None:
                expected = dict(pose=baseline["pose"], stamp=baseline["camera_stamp"])
                if isinstance(command, Walk):
                    expected.update(distance=command.distance, bearing=command.bearing)
                expected["lidar"] = lidar
                action += " " + shlex.quote(json.dumps(expected, allow_nan=False))
            channel = client.exec_command(
                env + "exec python3 -u -c " + shlex.quote(script) + " " + action, timeout=18
            )
            exchange(channel, command, receive, cancel)

        yield dispatch


def execute(device, command, receive):
    with session(device) as dispatch:
        dispatch(command, receive)


def exchange(channel, command, receive, cancel=None):
    stdin, stdout, stderr = channel
    done = Event()

    def heartbeat():
        while not done.wait(0.09):
            try:
                if cancel and cancel.is_set():
                    stdin.channel.sendall(b"!")
                    return
                stdin.channel.sendall(b".")
            except OSError:
                break

    if command:
        Thread(target=heartbeat, daemon=True).start()
    try:
        for line in stdout:
            data = json.loads(line)
            kind = data.pop("kind")
            receive(kind, data)
            if kind == "service.failed":
                raise RuntimeError(data["reason"])
            if kind == "service.finished":
                return
        raise RuntimeError("service_disconnected")
    finally:
        done.set()
        stdin.channel.shutdown_write()
