"""Go2 only. Camera input and loopback JPEG upload. No motion interfaces."""
import argparse
import io
import sys
import time
import urllib.request
from PIL import Image

TOPIC = "/camera/camera/color/image_raw"


def jpeg(width, height, encoding, step, data):
    fmt = {"bgr8": "BGR", "rgb8": "RGB"}[encoding]
    image = Image.frombytes("RGB", (width, height), bytes(data), "raw", fmt, step, 1)
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=90)
    return out.getvalue()


def upload(opener, token, data, port=5804):
    request = urllib.request.Request("http://127.0.0.1:%d/frame" % port, data,
        {"Content-Type": "image/jpeg", "Authorization": "Bearer " + token})
    with opener.open(request, timeout=4) as response:
        if response.status != 204:
            raise ValueError("Upload rejected")


def ros_frames():
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Image as SensorImage
    rclpy.init(args=[])
    node = rclpy.create_node("go2_preview_only")
    latest = []
    def receive(msg):
        latest[:] = [msg]
    node.create_subscription(SensorImage, TOPIC, receive, qos_profile_sensor_data)
    last = time.monotonic()
    try:
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=1.0)
            if latest:
                m = latest.pop()
                last = time.monotonic()
                yield m.width, m.height, m.encoding, m.step, m.data
            elif time.monotonic() - last > 8:
                print("No frames on " + TOPIC + ". Check camera publisher or use --direct.", flush=True)
                last = time.monotonic()
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


def direct_frames():
    import pyrealsense2 as rs
    pipeline, cfg = rs.pipeline(), rs.config()
    cfg.enable_stream(rs.stream.color, 640, 480, rs.format.bgr8, 30)
    pipeline.start(cfg)
    try:
        while True:
            frame = pipeline.wait_for_frames().get_color_frame()
            if frame:
                yield 640, 480, "bgr8", frame.get_stride_in_bytes(), frame.get_data()
    finally:
        pipeline.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--direct", action="store_true")
    args = parser.parse_args()
    token = sys.stdin.readline().strip()
    if not token:
        raise SystemExit("Launch from Windows preview.py")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    frames = direct_frames() if args.direct else ros_frames()
    due = 0
    print("Camera only:", "RealSense USB" if args.direct else TOPIC, flush=True)
    try:
        for frame in frames:
            if time.monotonic() < due:
                continue
            due = time.monotonic() + 1
            upload(opener, token, jpeg(*frame))
    finally:
        frames.close()


if __name__ == "__main__":
    main()
