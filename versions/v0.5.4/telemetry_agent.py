"""Read-only Go2 ROS 2 subscriber, sent over SSH stdin. Python 3.8."""
import json
import math
from pathlib import Path
from time import monotonic
import rclpy
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
from nav_msgs.msg import Odometry
from geometry_msgs.msg import Twist
from std_msgs.msg import Bool

try:
    from unitree_go.msg import SportModeState
except ImportError:
    SportModeState = None

TOPICS = {"odom": "/utlidar/robot_odom", "cmd": "/cmd_vel_bridge",
          "enable": "/planning/cmd_vel_enable", "sport": "/lf/sportmodestate",
          "fast": "/sportmodestate"}
MODULES = ["unitree_driver.py", "ros_bridge.py", "s2_router.py", "utlidar_bridge.py"]


def processes():
    alive = {name: False for name in MODULES}
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            args = (folder/"cmdline").read_bytes().split(b"\0")
            if not Path(args[0].decode()).name.startswith("python"):
                continue
            for arg in args[1:]:
                if not arg.startswith(b"-"):
                    name = Path(arg.decode()).name
                    if name in alive:
                        alive[name] = True
                    break
        except (OSError, UnicodeError):
            continue
    return alive


def velocity(t):
    return dict(vx=t.linear.x, vy=t.linear.y, wz=t.angular.z)


def odom(m):
    pos=m.pose.pose.position
    q=m.pose.pose.orientation
    angle=math.degrees(math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z)))
    return dict(x=pos.x,y=pos.y,z=pos.z,yaw=angle,parent=m.header.frame_id,
                child=m.child_frame_id,stamp=m.header.stamp.sec+m.header.stamp.nanosec/1e9,
                **velocity(m.twist.twist))


def sport(m):
    return dict(mode=int(m.mode),gait=int(m.gait_type),height=float(m.body_height),
                vx=float(m.velocity[0]),vy=float(m.velocity[1]),wz=float(m.yaw_speed),
                error=getattr(m,"error_code",None))


def main():
    rclpy.init(args=[])
    node=rclpy.create_node("navigate_planner_readonly",start_parameter_services=False)
    qos=QoSProfile(depth=4,reliability=ReliabilityPolicy.BEST_EFFORT,
                   durability=DurabilityPolicy.VOLATILE)
    latest,counts,errors={}, {}, {}
    def subscribe(name,kind,extract):
        def receive(m):
            try:
                data=extract(m)
                json.dumps(data,allow_nan=False)
                latest[name]=(monotonic(),data)
                counts[name]=counts.get(name,0)+1
                errors.pop(name,None)
            except (ValueError,TypeError,AttributeError,IndexError) as exc:
                errors[name]=type(exc).__name__
        node.create_subscription(kind,TOPICS[name],receive,qos)
    subscribe("odom",Odometry,odom)
    subscribe("cmd",Twist,velocity)
    subscribe("enable",Bool,lambda m:dict(enabled=m.data))
    if SportModeState:
        subscribe("sport",SportModeState,sport)
        subscribe("fast",SportModeState,sport)
    else:
        errors["sport"]="unitree_go unavailable"
    start=monotonic()
    refresh=0
    publish=0
    rates={}
    prev={}
    try:
        while rclpy.ok():
            rclpy.spin_once(node,timeout_sec=.04)
            t=monotonic()
            if t< publish:
                continue
            publish=t+.2
            if t>=refresh:
                procs=processes()
                pubs={k:node.count_publishers(v) for k,v in TOPICS.items()}
                subs=node.count_subscribers(TOPICS["cmd"])
                if t-start>=.8:
                    rates={k:round((v-prev.get(k,0))/(t-start),1) for k,v in counts.items()}
                    prev=counts.copy()
                    start=t
                refresh=t+1
            samples={k:dict(age=round(t-stamp,3),hz=rates.get(k),**fields)
                     for k,(stamp,fields) in latest.items()}
            print(json.dumps(dict(samples=samples,publishers=pubs,cmd_subs=subs,
                                  processes=procs,errors=errors,t=t),allow_nan=False),flush=True)
    except (BrokenPipeError,KeyboardInterrupt):
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__=="__main__":
    main()
