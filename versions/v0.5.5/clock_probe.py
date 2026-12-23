import rclpy,time,statistics
from nav_msgs.msg import Odometry
from sensor_msgs.msg import Image
from rclpy.qos import qos_profile_sensor_data
rclpy.init()
n=rclpy.create_node('pose_sync_check',start_parameter_services=False)
def sample(group):
    def cb(msg):
        group.append(n.get_clock().now().nanoseconds/1e9-msg.header.stamp.sec-msg.header.stamp.nanosec/1e9)
    return cb
cam,odo=[],[]
n.create_subscription(Image,'/camera/camera/color/image_raw',sample(cam),qos_profile_sensor_data)
n.create_subscription(Odometry,'/utlidar/robot_odom',sample(odo),qos_profile_sensor_data)
t=time.monotonic()
while time.monotonic()-t<5:
    rclpy.spin_once(n,timeout_sec=.1)
for name,a in [('camera',cam),('odom',odo)]:
    print(name,len(a),(min(a),statistics.median(a),max(a)) if a else None)
n.destroy_node()
rclpy.shutdown()
