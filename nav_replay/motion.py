"""Read-only motion estimates from timestamped v0.5.5 evidence."""
from dataclasses import asdict, dataclass
import math

from .events import Recording


@dataclass(frozen=True)
class Motion:
    forward_m: float
    left_m: float
    yaw_change_deg: float
    yaw_deg: float
    motion: str


def classify(forward, left, turn):
    if abs(turn) >= 150:
        return "UTURN"
    if abs(turn) >= 35:
        return "LEFT" if turn > 0 else "RIGHT"
    if math.hypot(forward, left) < .05:
        return "STILL"
    if abs(left) > abs(forward):
        return "SIDEWAYS"
    return "FORWARD" if forward > 0 else "BACKWARD"


def number(obj, key):
    val = obj.get(key)
    if type(val) not in (int, float) or not math.isfinite(val):
        raise ValueError(f"{key} 缺失或无效")
    return val


def estimate(rows):
    """Use every intervening frame for yaw unwrapping, not just the endpoints."""
    if len(rows) < 2:
        raise ValueError("缺少前帧")
    turn = 0.0
    for i, row in enumerate(rows):
        pose = row.get("pose")
        if row.get("reason") != "estimated" or not isinstance(pose, dict):
            raise ValueError(f"位姿不可用 · {row.get('reason')}")
        if not 0 < number(row, "gap_ms") <= 50:
            raise ValueError("里程计插值间隔异常")
        for key in ("frame_id", "epoch", "segment"):
            if type(row.get(key)) is not int:
                raise ValueError(f"{key} 无效")
        if not row.get("reference"):
            raise ValueError("坐标系未知")
        stamp = number(row, "camera_stamp")
        x, y, yaw = (number(pose, k) for k in ("x", "y", "yaw"))
        if not i:
            x0, y0, yaw0 = x, y, yaw
            continue
        prev = rows[i-1]
        if row["frame_id"] != prev["frame_id"] + 1:
            raise ValueError("缺帧或乱序")
        if any(row[k] != prev[k] for k in ("epoch", "segment", "reference")):
            raise ValueError("里程计分段或坐标系改变")
        if not 0 < stamp - prev["camera_stamp"] <= 3:
            raise ValueError("相机时间倒退或断流")
        step = (yaw - prev["pose"]["yaw"] + 180) % 360 - 180
        if abs(step) == 180:
            raise ValueError("单步转向不明确")
        turn += step
    c, s = math.cos(math.radians(yaw0)), math.sin(math.radians(yaw0))
    forward = round(c*(x-x0) + s*(y-y0), 4)
    left = round(c*(y-y0) - s*(x-x0), 4)
    turn = round(turn, 2)
    return Motion(forward, left, turn, round(yaw, 2), classify(forward, left, turn))


def analyze(sync, comparison=None):
    rows = {e["payload"]["frame_id"]: e["payload"] for e in sync.events}
    if not rows or len(rows) != len(sync.events):
        raise ValueError("同步记录为空或帧号重复")
    if comparison is None:
        spans = list(zip(rows, list(rows)[1:]))
        suffix = "frames"
    else:
        spans = []
        for e in comparison.events:
            if e["type"] != "evidence.received":
                continue
            ids = e["payload"]["frames"]
            if len(ids) != 3 or not ids[0] < ids[1] < ids[2]:
                raise ValueError("对照窗口帧顺序无效")
            if any(i not in rows or sync.images[i] != comparison.images[i] for i in ids):
                raise ValueError("对照图片与同步归档不一致")
            spans.append(ids[-2:])
        suffix = "windows"
    if not spans:
        raise ValueError("没有可分析的区间")
    run = Recording(f"{sync.run_id}-motion-{suffix}")
    for a, b in spans:
        payload = dict(frames=[a, b], source_run=sync.run_id)
        if comparison is not None:
            payload["window_run"] = comparison.run_id
        run.images.update({i: sync.images[i] for i in (a, b)})
        try:
            if b <= a or b-a >= len(rows):
                raise ValueError("区间乱序或缺帧")
            result = estimate([rows[i] for i in range(a, b+1)])
        except (ValueError, KeyError) as exc:
            payload.update(error=str(exc), motion="UNKNOWN")
            kind = "motion.failed"
        else:
            payload.update(asdict(result))
            kind = "motion.estimated"
        run.emit("odometry", kind, payload, correlation_id=f"{sync.run_id}:{a}-{b}")
    return run
