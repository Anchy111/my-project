"""One inference-only session over a dedicated local SSH tunnel. No actuator interface."""
import base64
import http.client
import json
import math
import time
from uuid import uuid4

STOP_THRESHOLD = 0.8


def exchange(path, body=None, content_type=None):
    conn = http.client.HTTPConnection("127.0.0.1", 5803, timeout=90 if body else 6)
    try:
        headers = {"Content-Type": content_type} if body else {}
        conn.request("POST" if body else "GET", path, body, headers)
        response = conn.getresponse()
        data = json.loads(response.read(8 * 1024 * 1024))
        if not isinstance(data, dict):
            raise ValueError("VLN 响应格式错误")
        if path == "/frame" and response.status == 503 and data.get("error") == "no frame yet":
            return None
        if response.status != 200:
            raise ValueError(f"{path} HTTP {response.status}")
        return data
    finally:
        conn.close()


def finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def stamp(frame):
    if frame is None:
        return None
    if not finite(frame.get("ts")):
        raise ValueError("缓存时间无效")
    return frame["ts"]


def multipart(jpeg, text, reset):
    boundary = uuid4().hex
    data = json.dumps(dict(instruction=text, reset=reset))
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="data"\r\n\r\n{data}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="frame.jpg"\r\n'
            'Content-Type: image/jpeg\r\n\r\n')
    return head.encode() + jpeg + f"\r\n--{boundary}--\r\n".encode(), "multipart/form-data; boundary=" + boundary


def verify(result, cached, previous, jpeg, text):
    ts = stamp(cached)
    if ts is None or (previous is not None and ts <= previous):
        raise ValueError("本次推理未产生新缓存")
    if cached["instruction"] != text or base64.b64decode(cached["image_b64"], validate=True) != jpeg:
        raise ValueError("缓存图像或指令不一致")
    points, prob, mode = result["waypoints"], result["stop_prob"], result["mode"]
    if (result.get("status") != "ok" or type(mode) is not int or mode not in (0, 1, 2)
            or not finite(prob) or not 0 <= prob <= 1 or not isinstance(points, list)
            or len(points) != 5 or any(not isinstance(p, list) or len(p) != 3
                                      or not all(map(finite, p)) for p in points)):
        raise ValueError("轨迹或停止概率无效")
    for key in ("waypoints", "stop_prob", "mode", "rem_est", "trajectory"):
        if key in result and cached["decision"].get(key) != result[key]:
            raise ValueError("缓存决策不匹配")
    return ts


class Traj5:
    def __init__(self, request=exchange):
        self.request = request
        self.ready = False

    def begin(self, text, *, expected):
        self.ready = False
        health = self.request("/health")
        cfg = health["config"]
        if health.get("model_loaded") is not True or cfg.get("policy") != "traj5":
            raise ValueError("traj5 未加载")
        if stamp(self.request("/frame")) != expected:
            raise ValueError("缓存已变化，请重新核对独占状态")
        self.text, self.ts, self.count, self.hits = text, expected, 0, 0
        self.ready = True
        return {k: cfg.get(k) for k in ("policy", "num_history", "num_near_frames", "resize")}

    def step(self, jpeg, *, geometry=False):
        if not self.ready:
            raise ValueError("推理未启动或已经结束")
        self.ready = False  # An ambiguous POST failure must never be retried automatically.
        if stamp(self.request("/frame")) != self.ts:
            raise ValueError("其他请求改变了 VLN 缓存")
        reset = self.count == 0
        start = time.monotonic()
        result = self.request("/navigate", *multipart(jpeg, self.text, reset))
        elapsed = round(1000 * (time.monotonic() - start), 1)
        cached = self.request("/frame")
        self.ts = verify(result, cached, self.ts, jpeg, self.text)
        extra = {}
        if geometry:
            for name in ("d", "phi", "psi"):
                values = result.get(name)
                if (not isinstance(values, list) or len(values)!=5 or not all(map(finite, values))
                        or cached["decision"].get(name)!=values):
                    raise ValueError(f"服务器 {name} 数组无效或与回读结果不同")
                extra[name] = values
        self.count += 1
        self.hits = self.hits + 1 if result["stop_prob"] > STOP_THRESHOLD else 0
        self.ready = self.hits < 2
        return dict(ts=self.ts, reset=reset, latency_ms=elapsed, stop_threshold=STOP_THRESHOLD, hits=self.hits,
                    stop_candidate=not self.ready, mode=result["mode"],
                    waypoints=result["waypoints"], stop_prob=result["stop_prob"], **extra)

