"""Go2 one-shot SSH service. Pose interpolation from v0.5.5."""

import sys, os, struct, select
import base64
from bisect import bisect_left
from collections import deque
import io
import json
import math
import time

CAMERA = "/camera/camera/color/image_raw"
ODOM = "/utlidar/robot_odom"


def wrap(deg):
    return (deg + 180) % 360 - 180


def relative(a, b):
    x, y = b["x"] - a["x"], b["y"] - a["y"]
    c, s = math.cos(math.radians(a["yaw"])), math.sin(math.radians(a["yaw"]))
    return dict(forward=c * x + s * y, left=-s * x + c * y, turn=wrap(b["yaw"] - a["yaw"]))


class Buffer:
    def __init__(self):
        self.rows = deque(maxlen=3000)
        self.epoch = 0

    def add(self, t, now, pose, ref):
        if not t > 0 or not all(math.isfinite(v) for v in pose.values()):
            return
        if self.rows:
            prev, delay, _, src = self.rows[-1]
            if ref != src or t < prev - 0.5 or abs(now - t - delay) > 0.5:
                self.rows.clear()
                self.epoch += 1
            elif t <= prev:
                return
        self.rows.append((t, now - t, pose, ref))
        while self.rows[0][0] < t - 10:
            self.rows.popleft()

    def match(self, stamp):
        r = list(self.rows)
        result = dict(epoch=self.epoch, pose=None)
        if len(r) < 30 or r[-1][0] - r[0][0] < 0.5:
            return dict(result, reason="warming")
        # The odometry clock is separate. Approximate offset using low-latency
        # samples. Residual one-way transport delay cannot be determined here.
        offsets = sorted(v[1] for v in r if v[0] >= r[-1][0] - 5)
        offset = offsets[len(offsets) // 20]
        spread = (offsets[len(offsets) // 2] - offset) * 1000
        target = stamp - offset
        result.update(offset_s=offset, spread_ms=spread, odom_target=target)
        if spread > 30:
            return dict(result, reason="clock_jitter")
        k = bisect_left([v[0] for v in r], target)
        if k == 0 or k == len(r):
            return dict(result, reason="no_bracket")
        a, _, p, ref = r[k - 1]
        b, _, q, _ = r[k]
        result.update(
            odom_before=a,
            odom_after=b,
            gap_ms=1000 * (b - a),
            nearest_ms=1000 * min(target - a, b - target),
            reference=ref,
        )
        if b - a > 0.050:
            return dict(result, reason="odom_gap")
        w = (target - a) / (b - a)
        pose = {key: p[key] + (q[key] - p[key]) * w for key in ("x", "y", "z")}
        pose["yaw"] = wrap(p["yaw"] + wrap(q["yaw"] - p["yaw"]) * w)
        return dict(result, pose=pose, reason="estimated")


def stamp(m):
    return m.header.stamp.sec + m.header.stamp.nanosec / 1e9


CMD = "/cmd_vel_bridge"
now = time.monotonic


def send(kind, **data):
    print(json.dumps(dict(kind=kind, **data), allow_nan=False), flush=True)


def neutral(remote):
    if bytes(remote[:2]) != b"\x55\x51":
        return False
    axes = struct.unpack_from("<5f", bytes(remote), 4)
    return not any(remote[2:4]) and all(abs(a) < 0.08 for a in axes)


def corridor(m):
    """Conservative extra veto for a supervised level-floor trial, in base_link."""
    import numpy as np

    if (
        m.header.frame_id != "base_link"
        or m.height != 1
        or m.is_bigendian
        or [(f.name, f.offset, f.datatype) for f in m.fields[:3]]
        != [("x", 0, 7), ("y", 4, 7), ("z", 8, 7)]
    ):
        raise RuntimeError("unknown_cloud_format")
    a = np.ndarray((m.width, 3), dtype="<f4", buffer=m.data, strides=(m.point_step, 4))
    a = a[np.isfinite(a).all(axis=1)]
    # Exclude the quadruped's own near returns. Keep the stop margin on either side.
    a = a[(a[:, 0] > 0.40) & (a[:, 0] < 2) & (abs(a[:, 1]) < 0.52)]
    floor = a[(a[:, 2] < -0.25) & (a[:, 2] > -0.42) & (a[:, 0] < 1.15) & (abs(a[:, 1]) < 0.25)]
    obs = a[(a[:, 2] >= -0.235) & (a[:, 2] < 0.6)]
    point = obs[obs[:, 0].argmin()].tolist() if len(obs) else None
    return len(floor), point


def clearance(scans, t, distance):
    fresh = [s for s in scans if 0 <= t - s[0] < 0.45]
    if len(fresh) < 3 or t - fresh[-1][0] > 0.18 or sum(s[1] for s in fresh) < 40:
        raise RuntimeError("insufficient_lidar")
    points = [p for _, _, p in fresh if p is not None]
    nearest = min(points, key=lambda p: p[0]) if points else None
    limit = 0.65 + distance
    return dict(
        nearest_xyz=nearest,
        required_m=limit,
        half_width_m=0.52,
        scans=len(fresh),
        clear=not nearest or nearest[0] > limit,
    )


def walk_velocity(d, distance, bearing, elapsed):
    if not (0.12 <= distance <= 0.30 and abs(bearing) <= 12):
        raise RuntimeError("invalid_leg")
    x, y, yaw = d["forward"], d["left"], d["turn"]
    a = math.radians(bearing)
    along = x * math.cos(a) + y * math.sin(a)
    cross = y * math.cos(a) - x * math.sin(a)
    if not (along >= -0.025 and abs(cross) < 0.06 and abs(yaw) < 10):
        raise RuntimeError("leg_deviation")
    if along >= distance - 0.045:
        return None
    if elapsed >= 2.6 or (elapsed > 1.3 and along < 0.025):
        raise RuntimeError("walk_timeout")
    heading = a - math.radians(yaw)
    return 0.28 * math.cos(heading), max(-0.06, min(0.06, 0.28 * math.sin(heading) - 0.6 * cross))


def s2_target(intent, origin):
    if intent["topic"] != "/polar_goal":
        raise RuntimeError("s2_non_goal")
    x, y, yaw = intent["world"]
    d = relative(origin, dict(x=x, y=y, yaw=math.degrees(yaw)))
    if not (all(map(math.isfinite, (x, y, yaw))) and 0.45 <= math.hypot(x-origin["x"], y-origin["y"]) <= 2.5
            and d["forward"] > 0 and abs(d["left"]) <= 0.25 and abs(d["turn"]) <= 30):
        raise RuntimeError("s2_outside_straight_approach")
    return x, y, yaw


def main():
    import rclpy, fcntl
    from rclpy.qos import qos_profile_sensor_data as qos
    from geometry_msgs.msg import Twist
    from sensor_msgs.msg import Image
    from nav_msgs.msg import Odometry
    from unitree_go.msg import LowState, SportModeState
    from PIL import Image as PIL

    action = sys.argv[1]
    if action not in ("s2", "probe", "survey", "walk", "left8", "left15", "right15"):
        raise ValueError("unsupported")
    moving = action not in ("probe", "survey")
    expected = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    if action == "s2":
        native_client = load_client()
        prediction = expected["prediction"]
        if not 0 <= prediction["stop_prob"] <= STOP_THRESHOLD or prediction["stop_candidate"]:
            raise RuntimeError("s2_stop_pending")
    walking = action == "walk"
    use_scan = action in ("walk", "survey") or expected.get("lidar")
    distance = expected["distance"] if walking else 0
    bearing = expected["bearing"] if walking else 0
    if walking:
        walk_velocity(dict(forward=0, left=0, turn=0), distance, bearing, 0)
    lock = open(os.path.expanduser("~/.nav_turn.lock"), "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    rclpy.init(args=[])
    node = rclpy.create_node("nav_turn_agent")
    buf = Buffer()
    latest = {}
    history = deque(maxlen=250)
    sport_samples = deque(maxlen=600)
    violations = set()
    scans = deque(maxlen=32)
    if use_scan:
        from sensor_msgs.msg import PointCloud2

        last_scan = [0]

        def scan(m):
            if stamp(m) > last_scan[0]:
                last_scan[0] = stamp(m)
                scans.append((now(), *corridor(m)))

        node.create_subscription(PointCloud2, "/utlidar/cloud_base", scan, qos)

    def clock():
        return node.get_clock().now().nanoseconds / 1e9

    def odometry(m):
        pos = m.pose.pose.position
        q = m.pose.pose.orientation
        if not 0.95 < sum(a * a for a in (q.x, q.y, q.z, q.w)) < 1.05:
            return
        yaw = math.degrees(math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z)))
        pose = dict(x=pos.x, y=pos.y, z=pos.z, yaw=yaw)
        if buf.rows and stamp(m) <= buf.rows[-1][0]:
            return
        buf.add(stamp(m), clock(), pose, [m.header.frame_id, m.child_frame_id])
        if buf.rows and buf.rows[-1][0] == stamp(m):
            history.append((now(), pose))
            latest["odom"] = (now(), m)

    node.create_subscription(Odometry, ODOM, odometry, qos)
    for name, cls, topic in (
        ("camera", Image, CAMERA),
        ("sport", SportModeState, "/sportmodestate"),
        ("low", LowState, "/lowstate"),
    ):

        def callback(m, k=name):
            latest[k] = (now(), m)
            if k == "sport":
                sport_samples.append((now(), m.error_code))
                if m.error_code != 100:
                    violations.add("sport_state_changed")
            if k == "low" and not neutral(m.wireless_remote):
                violations.add("remote_override")

        node.create_subscription(cls, topic, callback, qos)

    def spin():
        rclpy.spin_once(node, timeout_sec=0.01)

    def state():
        s = latest["sport"][1]
        low = latest["low"][1]
        pubs = [i.node_name for i in node.get_publishers_info_by_topic(CMD)]
        subs = [i.node_name for i in node.get_subscriptions_info_by_topic(CMD)]
        return dict(
            publishers=pubs,
            bridge="unitree_ros_bridge" in subs,
            samples=len(sport_samples),
            violations=sorted(violations),
            error_code=int(s.error_code),
            mode=int(s.mode),
            height=s.body_height,
            remote_idle=neutral(low.wireless_remote),
            soc=int(low.bms_state.soc),
            yaw_rate=s.yaw_speed,
            speed=math.hypot(*s.velocity[:2]),
        )

    def stable():
        r = [p for t, p in history if t > now() - 0.7]
        if len(r) < 20 or history[0][0] > now() - 0.6:
            return False
        return all(
            abs(wrap(p["yaw"] - r[-1]["yaw"])) < 1
            and math.hypot(p["x"] - r[-1]["x"], p["y"] - r[-1]["y"]) < 0.02
            for p in r
        )

    def fresh():
        return len(latest) == 4 and all(now() - t < 0.2 for t, m in latest.values())

    def capture(frame):
        marker = clock()
        end = now() + 6
        while now() < end:
            spin()
            if not fresh() or not stable():
                continue
            m = latest["camera"][1]
            ts = stamp(m)
            if ts <= marker or not 0 <= clock() - ts < 0.45:
                continue
            until = now() + 0.09
            while now() < until:
                spin()
            match = buf.match(ts)
            if not match["pose"] or not fresh() or not stable():
                continue
            fmt = {"rgb8": "RGB", "bgr8": "BGR"}[m.encoding]
            image = PIL.frombytes("RGB", (m.width, m.height), bytes(m.data), "raw", fmt, m.step, 1)
            data = io.BytesIO()
            image.save(data, "JPEG", quality=88)
            send(
                "evidence.received",
                frame_id=frame,
                camera_stamp=ts,
                **match,
                jpeg=base64.b64encode(data.getvalue()).decode()
            )
            return match
        raise RuntimeError("no_fresh_synchronized_pair")

    last_cmd = [0.0]

    def heard_command(m):
        last_cmd[0] = now()
        if not active[0] and any(abs(v) > 0.001 for v in (m.linear.x, m.linear.y, m.angular.z)):
            violations.add("another_velocity_command")

    active = [False]
    node.create_subscription(Twist, CMD, heard_command, qos)
    beat = [0.0]

    def guard():
        if select.select([0], [], [], 0)[0]:
            raw = os.read(0, 4096)
            if not raw or raw.strip(b"."):
                raise RuntimeError("cancelled")
            beat[0] = now()
        if now() - beat[0] > 0.35 or not fresh():
            raise RuntimeError("missing_heartbeat_or_sensor")
        s = state()
        check(s)
        if buf.epoch or not buf.rows or buf.rows[-1][3] != ["odom", "base_link"]:
            raise RuntimeError("odom_changed")
        return s

    def drive(before):
        from std_msgs.msg import Bool

        guard()
        stop = node.create_publisher(Bool, "/polar_stop", 1)
        pub = node.create_publisher(Twist, CMD, 1)
        deadline = now() + 1
        while now() < deadline:
            spin()
            guard()
        if [x.node_name for x in node.get_subscriptions_info_by_topic("/polar_stop")] != [
            "s2_router"
        ] or pub.get_subscription_count() < 2:
            raise RuntimeError("missing_receiver")
        reserved = now()
        stop.publish(Bool(data=True))
        send("motion.reserve")
        deadline = now() + 1.5
        while now() < deadline:
            spin()
            guard()
        if last_cmd[0] < reserved or now() - last_cmd[0] < 0.45 or not stable() or not idle(guard()):
            raise RuntimeError("not_idle")
        origin = buf.rows[-1][2]
        drift = relative(before["pose"], origin)
        if abs(drift["turn"]) > 1 or math.hypot(drift["forward"], drift["left"]) > 0.025:
            raise RuntimeError("baseline_changed")
        direction = -1 if action == "right15" else 1
        target, rate, timeout = (
            (8, 0.42, 0.48) if action == "left8" else (15 * direction, 0.50 * direction, 1.05)
        )
        if use_scan:
            space = clearance(scans, now(), distance)
            send("lidar.checked", **space)
            if not space["clear"]:
                raise RuntimeError("obstacle_before_motion")
        active[0] = True
        if walking:
            timeout = 2.6
            send("motion.started", target_m=distance, bearing_deg=bearing, timeout_s=timeout)
        else:
            send("motion.started", target_deg=target, rate_rad_s=rate, timeout_s=timeout)
        cmd = Twist()
        cmd.angular.z = 0.0 if walking else rate
        start = now()
        tick = start
        report = start
        failure = None
        try:
            while True:
                spin()
                s = guard()
                d = relative(origin, buf.rows[-1][2])
                if use_scan and not clearance(scans, now(), max(0.0, distance - d["forward"]))["clear"]:
                    raise RuntimeError("clearance_lost")
                if walking:
                    velocity = walk_velocity(d, distance, bearing, now() - start)
                    if not velocity:
                        break
                    cmd.linear.x, cmd.linear.y = velocity
                    if now() >= report:
                        send("walk.progress", delta=d, elapsed_s=now() - start)
                        report = now() + 0.2
                else:
                    if direction * d["turn"] < -1.5 or math.hypot(d["forward"], d["left"]) > 0.04:
                        raise RuntimeError("unexpected_displacement")
                    if direction * d["turn"] >= abs(target) - 2 or now() - start >= timeout:
                        break
                if now() >= tick:
                    pub.publish(cmd)
                    tick = now() + 0.035
        except RuntimeError as exc:
            failure = exc
        finally:
            elapsed = now() - start
            pub.publish(Twist())
            zero_delta = relative(origin, buf.rows[-1][2]) if buf.rows else None
            hold_zero(lambda: pub.publish(Twist()), spin)
            active[0] = False
            send("motion.zero", elapsed_s=elapsed, delta=zero_delta)
        if failure:
            send("motion.interrupted", reason=str(failure))
            raise failure
        settle(origin)

    def drive_s2(before):
        from geometry_msgs.msg import PoseStamped
        from std_msgs.msg import Bool, String

        # Only use the installed native client's selection, not its control thread.
        preview = Preview(native_client, STOP_THRESHOLD)
        modes = []
        node.create_subscription(String, "/navigation/mode", lambda m: modes.append(m.data), 10)
        stop = node.create_publisher(Bool, "/polar_stop", 10)
        goal = node.create_publisher(PoseStamped, "/polar_goal", 10)
        deadline = now() + 1.5
        while now() < deadline:
            spin()
            guard()
        for topic in ("/polar_goal", "/polar_stop"):
            if [s.node_name for s in node.get_subscriptions_info_by_topic(topic)] != ["s2_router"]:
                raise RuntimeError("s2_receiver_missing")
        if ([p.node_name for p in node.get_publishers_info_by_topic("/navigation/mode")] != ["s2_router"]
                or [p.node_name for p in node.get_publishers_info_by_topic("/polar_goal")] != [node.get_name()]
                or node.get_publishers_info_by_topic("/polar_decision")
                or "scan_planner_node" not in [s.node_name for s in node.get_subscriptions_info_by_topic("/move_base_simple/goal")]):
            raise RuntimeError("s2_ownership")
        origin = buf.rows[-1][2]
        check_baseline(expected, origin, clock())
        if not stable() or not idle(guard()):
            raise RuntimeError("not_idle")
        intent = preview.decide(expected["prediction"], [origin["x"], origin["y"], math.radians(origin["yaw"])])
        x, y, yaw = s2_target(intent, origin)
        msg = PoseStamped()
        msg.header.frame_id = "world"
        msg.pose.position.x, msg.pose.position.y = x, y
        msg.pose.orientation.z = math.sin(yaw / 2)
        msg.pose.orientation.w = math.cos(yaw / 2)
        send("s2.selected", **intent)
        modes.clear()
        stop.publish(Bool(data=True))
        send("motion.reserve")
        deadline = now() + 1.5
        while now() < deadline:
            spin()
            guard()
        if not modes or modes[-1] != "STOP" or not stable() or not idle(guard()):
            raise RuntimeError("s2_reserve_unconfirmed")
        check_baseline(expected, buf.rows[-1][2], clock())
        modes.clear()
        active[0] = True
        start = report = now()
        interrupted = None
        try:
            msg.header.stamp = node.get_clock().now().to_msg()
            goal.publish(msg)
            send("motion.started", target_world=intent["world"], slots=intent["slots"])
            accepted = False
            while True:
                spin()
                s = guard()
                elapsed = now() - start
                p = buf.rows[-1][2]
                d = relative(origin, p)
                remaining = math.hypot(x-p["x"], y-p["y"])
                if any(mode != "PLANNER" for mode in modes):
                    raise RuntimeError("s2_interrupted")
                if modes and not accepted:
                    accepted = True
                    send("s2.accepted", mode="PLANNER")
                if now() >= report:
                    send("s2.progress", delta=d, remaining=remaining, elapsed=elapsed, speed=s["speed"])
                    report = now() + 0.25
                if accepted and remaining <= 0.35:
                    break
                if not accepted and elapsed > 1.2:
                    raise RuntimeError("s2_no_ack")
                if elapsed > 8:
                    raise RuntimeError("s2_goal_timeout")
                if elapsed > 3 and math.hypot(d["forward"], d["left"]) < 0.1:
                    raise RuntimeError("s2_insufficient_progress")
                if d["forward"] < -0.08 or abs(d["left"]) > 0.35 or abs(d["turn"]) > 35:
                    raise RuntimeError("s2_unexpected_path")
        except RuntimeError as exc:
            interrupted = str(exc)
        finally:
            modes.clear()
            stop.publish(Bool(data=True))
            until = now() + 0.45
            while now() < until:
                spin()
            active[0] = False
        if not modes or modes[-1] != "STOP":
            raise RuntimeError("s2_stop_unconfirmed")
        send("s2.stopped", mode="STOP", interrupted=interrupted)
        settle(origin)
        return interrupted

    def settle(origin):
        deadline = now() + 5
        quiet = now()
        while now() < deadline:
            spin()
            s = guard()
            if not stable() or s["speed"] > 0.04 or abs(s["yaw_rate"]) > 0.06:
                quiet = now()
            if now() - quiet > 0.8:
                send("motion.settled", stamp=clock(), delta=relative(origin, buf.rows[-1][2]), **s)
                return
        raise RuntimeError("stop_unconfirmed")

    try:
        end = now() + 3
        while now() < end:
            spin()
        if not fresh():
            raise RuntimeError("sensors_missing")
        initial = state()
        send("service.ready", **initial)
        if use_scan:
            space = clearance(scans, now(), distance)
            send("lidar.checked", **space)
            if moving and not space["clear"]:
                raise RuntimeError("obstacle_before_motion")
        if moving:
            check(initial)
            if not idle(initial) or not stable():
                raise RuntimeError("not_idle")
        before = capture(1)
        interrupted = None
        if moving:
            if expected:
                check_baseline(expected, before["pose"], clock())
            if action == "s2":
                interrupted = drive_s2(before)
            else:
                drive(before)
        else:
            end = now() + 1.8
            while now() < end:
                spin()
        after = capture(2)
        if before["epoch"] != after["epoch"] or before["reference"] != after["reference"]:
            raise RuntimeError("odom_changed")
        final = guard() if moving else state()
        if moving and not idle(final):
            raise RuntimeError("stop_unconfirmed")
        if interrupted:
            raise RuntimeError(interrupted)
        send("service.finished", delta=relative(before["pose"], after["pose"]), **final)
    finally:
        node.destroy_node()
        rclpy.shutdown()


def check_baseline(expected, actual, stamp):
    d = relative(expected["pose"], actual)
    if not (
        0 < stamp - expected["stamp"] < 50
        and abs(d["turn"]) < 2
        and math.hypot(d["forward"], d["left"]) < 0.03
    ):
        raise RuntimeError("decision_stale_or_pose_changed")


def hold_zero(publish, spin):
    # Keep sensor callbacks running throughout the 300 ms stop burst.
    for _ in range(10):
        publish()
        until = now() + 0.03
        while now() < until:
            spin()


def idle(s):
    return s["speed"] < 0.04 and abs(s["yaw_rate"]) < 0.06


def check(s):
    names = sorted(s["publishers"])
    expected = ["closed_loop_controller", "s2_router"]
    if names not in (expected, sorted(expected + ["nav_turn_agent"])) or not s["bridge"]:
        raise RuntimeError("unexpected_controller")
    # Go2 Free Walk profile only. Do not infer readiness from zero or switch modes.
    if s["error_code"] != 100 or s["samples"] < 20 or s["violations"]:
        raise RuntimeError("free_walk_not_confirmed")
    if not s["remote_idle"] or not 0.23 < s["height"] < 0.42 or s["soc"] < 20:
        raise RuntimeError("chassis_not_ready")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        send("service.failed", reason=str(exc) if type(exc) == RuntimeError else type(exc).__name__)
        sys.exit(1)
