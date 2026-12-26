"""Go2 Python 3.8. Only the decision methods of the pinned client are reused."""
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys
import time
from types import SimpleNamespace

CLIENT = Path.home() / "xfy/InternNav/scripts/realworld/http_internvla_client_traj5.py"
DIGEST = "18599f3dfaaca3fc05ba982ee03ff0313e4a0d99849e8c6058f46edd9ebbd6fe"


def load_client():
    if hashlib.sha256(CLIENT.read_bytes()).hexdigest() != DIGEST:
        raise RuntimeError("狗端客户端版本变化，请重新核对接口")
    spec = importlib.util.spec_from_file_location("original_traj5", CLIENT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PolarNavigator


class Preview:
    """No Node, publishers or control thread. Collect calls in memory."""

    def __init__(self, client, threshold):
        self.client = client
        # Native code compares with >=. Use the next binary64 for strict >,
        # including on Go2 Python 3.8 where math.nextafter is unavailable.
        import struct
        bits = struct.unpack(">Q", struct.pack(">d", threshold))[0]
        tau = struct.unpack(">d", struct.pack(">Q", bits + 1))[0]
        self.args = SimpleNamespace(stop_tau=tau, coord_actions="router", goal_order="back2front",
                                    continue_after_stop=False, min_goal_m=0.45, goal_max_m=2.5)
        self.decision_pub = SimpleNamespace(publish=self.discrete)
        self._stop_hits = 0
        self.finished = False
        self._last_turn_sign = 1

    def get_logger(self):
        return SimpleNamespace(info=lambda *_: None, warn=lambda *_: None)

    def _live_odom(self):
        return self.pose

    def _goal_candidates(self, wp):
        return self.client._goal_candidates(self, wp)

    def _execute_turn_chain(self, wp, psi_target):
        self.client._execute_turn_chain(self, wp, psi_target)

    def _ask_confirm(self, desc):
        return True

    def _arm_capture(self, why):
        pass

    def _publish_goal(self, x, y, yaw):
        self.intent = dict(topic="/polar_goal", world=[x, y, yaw],
                           slots=[row[0] + 1 for row in self._slot_plan])

    def _publish_stop(self):
        self.intent = dict(topic="/polar_stop", data=True)

    def discrete(self, msg):
        self.intent = dict(topic="/polar_decision", data=json.loads(msg.data))

    def decide(self, result, pose):
        if self.finished:
            raise ValueError("停止后不能再预测")
        self.intent = None
        self.pose = pose
        self.client._execute_waypoints(self, result, pose)
        if not self.intent:
            raise RuntimeError("原客户端没有产生决策")
        return self.intent


def fixtures():
    for length, yaw, stop in [(0.4, 0, 0), (0, 0.12, 0), (0, -0.12, 0),
                              (0.06, 0, 0), (0.4, 0, 0.81), (0.4, 0, 0.9)]:
        yield dict(waypoints=[[length*i, 0, yaw*i] for i in range(1, 6)], stop_prob=stop)


def observe(request):
    # nav_planner.traj5 is supplied with the worker by the PC.
    from nav_planner.traj5 import Traj5
    import rclpy
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import Image
    from rclpy.qos import qos_profile_sensor_data
    from PIL import Image as PIL
    import io

    vln = Traj5()
    vln.begin(request["instruction"], expected=request["expected"])
    rclpy.init(args=[])
    node = rclpy.create_node("native_preview")
    latest = {}

    def odom(msg):
        latest["odom"] = (time.monotonic(), msg)

    def image(msg):
        latest["image"] = (time.monotonic(), msg)

    node.create_subscription(Odometry, "/utlidar/robot_odom", odom, qos_profile_sensor_data)
    node.create_subscription(Image, "/camera/camera/color/image_raw", image, qos_profile_sensor_data)
    previous = 0
    try:
        for _ in range(request["frames"]):
            mark = node.get_clock().now().nanoseconds
            end = time.monotonic() + 8
            latest.clear()
            while time.monotonic() < end:
                rclpy.spin_once(node, timeout_sec=0.1)
                if len(latest) < 2:
                    continue
                ti, m = latest["image"]
                to, o = latest["odom"]
                ts = m.header.stamp.sec * 10**9 + m.header.stamp.nanosec
                if (ts > max(mark, previous) and 0 <= node.get_clock().now().nanoseconds-ts < 450000000
                        and abs(ti-to) < 0.1 and time.monotonic()-min(ti, to) < 0.2):
                    break
            else:
                raise TimeoutError("没有新鲜的 RGB 和里程计")
            previous = ts
            if (o.header.frame_id, o.child_frame_id) != ("odom", "base_link"):
                raise ValueError("意外里程计坐标系")
            p, q = o.pose.pose.position, o.pose.pose.orientation
            yaw = math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
            pose = [p.x, p.y, yaw]
            if not all(map(math.isfinite, pose)) or not 0.95 < sum(
                    v*v for v in (q.x, q.y, q.z, q.w)) < 1.05:
                raise ValueError("里程计无效")
            fmt = {"rgb8": "RGB", "bgr8": "BGR"}[m.encoding]
            rgb = PIL.frombytes("RGB", (m.width, m.height), bytes(m.data), "raw", fmt, m.step, 1)
            data = io.BytesIO()
            rgb.save(data, "JPEG", quality=90)
            result = vln.step(data.getvalue())
            yield dict(result, camera_ns=ts), pose
            if result["stop_candidate"]:
                return
            time.sleep(1)
    finally:
        node.destroy_node()
        rclpy.shutdown()


def run(request):
    from nav_planner.traj5 import STOP_THRESHOLD
    preview = Preview(load_client(), STOP_THRESHOLD)
    rows = observe(request) if request["online"] else (
        (item, [1, 2, math.pi/2]) for item in fixtures())
    for index, (result, pose) in enumerate(rows, 1):
        intent = preview.decide(result, pose)
        print(json.dumps(dict(index=index, pose=pose, prediction=result, intent=intent,
                              motion_sent=False), allow_nan=False), flush=True)


if __name__ == "__main__":
    run(json.loads(sys.stdin.readline()))
