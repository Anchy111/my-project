"""Go2 / Python 3.8. Subscriptions only; JPEG plus interpolated base pose."""
import base64
from bisect import bisect_left
from collections import deque
import io
import json
import math
import time

CAMERA="/camera/camera/color/image_raw"
ODOM="/utlidar/robot_odom"


def wrap(deg):
    return (deg+180)%360-180


def relative(a,b):
    x,y=b["x"]-a["x"],b["y"]-a["y"]
    c,s=math.cos(math.radians(a["yaw"])),math.sin(math.radians(a["yaw"]))
    return dict(forward=c*x+s*y,left=-s*x+c*y,turn=wrap(b["yaw"]-a["yaw"]))


class Buffer:
    def __init__(self):
        self.rows=deque(maxlen=3000)
        self.epoch=0

    def add(self,t,now,pose,ref):
        if not t>0 or not all(math.isfinite(v) for v in pose.values()):
            return
        if self.rows:
            prev,delay,_,src=self.rows[-1]
            if ref!=src or t<prev-.5 or abs(now-t-delay)>.5:
                self.rows.clear()
                self.epoch+=1
            elif t<=prev:
                return
        self.rows.append((t,now-t,pose,ref))
        while self.rows[0][0]<t-10:
            self.rows.popleft()

    def match(self,stamp):
        r=list(self.rows)
        result=dict(epoch=self.epoch,pose=None)
        if len(r)<30 or r[-1][0]-r[0][0]<.5:
            return dict(result,reason="warming")
        # The odometry clock is separate. Approximate offset using low-latency
        # samples. Residual one-way transport delay cannot be determined here.
        offsets=sorted(v[1] for v in r if v[0]>=r[-1][0]-5)
        offset=offsets[len(offsets)//20]
        spread=(offsets[len(offsets)//2]-offset)*1000
        target=stamp-offset
        result.update(offset_s=offset,spread_ms=spread,odom_target=target)
        if spread>30:
            return dict(result,reason="clock_jitter")
        k=bisect_left([v[0] for v in r],target)
        if k==0 or k==len(r):
            return dict(result,reason="no_bracket")
        a,_,p,ref=r[k-1]
        b,_,q,_=r[k]
        result.update(odom_before=a,odom_after=b,gap_ms=1000*(b-a),
                      nearest_ms=1000*min(target-a,b-target),reference=ref)
        if b-a>.050:
            return dict(result,reason="odom_gap")
        w=(target-a)/(b-a)
        pose={key:p[key]+(q[key]-p[key])*w for key in ("x","y","z")}
        pose["yaw"]=wrap(p["yaw"]+wrap(q["yaw"]-p["yaw"])*w)
        return dict(result,pose=pose,reason="estimated")


def stamp(m):
    return m.header.stamp.sec+m.header.stamp.nanosec/1e9


def main():
    import rclpy
    from rclpy.qos import QoSProfile,ReliabilityPolicy,DurabilityPolicy
    from sensor_msgs.msg import Image
    from nav_msgs.msg import Odometry
    from PIL import Image as PIL
    rclpy.init(args=[])
    node=rclpy.create_node("go2_image_pose_reader",start_parameter_services=False)
    buf=Buffer()
    pending=deque()
    last=[0,0]
    def clock():
        return node.get_clock().now().nanoseconds/1e9
    def odometry(m):
        pos=m.pose.pose.position
        q=m.pose.pose.orientation
        if not .95<sum(a*a for a in (q.x,q.y,q.z,q.w))<1.05:
            return
        yaw=math.degrees(math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z)))
        buf.add(stamp(m),clock(),dict(x=pos.x,y=pos.y,z=pos.z,yaw=yaw),
                [m.header.frame_id,m.child_frame_id])
    def camera(m):
        t=time.monotonic()
        if t<last[0] or stamp(m)==last[1]:
            return
        last[:]=[t+1,stamp(m)]
        pending.append((m,clock(),t))
    def qos(depth):
        return QoSProfile(depth=depth,reliability=ReliabilityPolicy.BEST_EFFORT,
                          durability=DurabilityPolicy.VOLATILE)
    node.create_subscription(Odometry,ODOM,odometry,qos(64))
    node.create_subscription(Image,CAMERA,camera,qos(1))
    try:
        while rclpy.ok():
            rclpy.spin_once(node,timeout_sec=.02)
            if not pending:
                continue
            m,arrival,t=pending[0]
            elapsed=time.monotonic()-t
            if elapsed<.08:
                continue
            ts=stamp(m)
            match=buf.match(ts)
            if match["reason"] in ("warming","no_bracket") and elapsed<.8:
                continue
            pending.popleft()
            if not -.02<=arrival-ts<=4:
                match=dict(pose=None,epoch=buf.epoch,reason="camera_clock")
            fmt={"rgb8":"RGB","bgr8":"BGR"}[m.encoding]
            image=PIL.frombytes("RGB",(m.width,m.height),bytes(m.data),"raw",fmt,m.step,1)
            data=io.BytesIO()
            image.save(data,"JPEG",quality=90)
            print(json.dumps(dict(camera_stamp=ts,camera_delay_ms=(arrival-ts)*1000,
                                  camera_frame=m.header.frame_id,**match,
                                  jpeg=base64.b64encode(data.getvalue()).decode()),
                             allow_nan=False),flush=True)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__=="__main__":
    main()
