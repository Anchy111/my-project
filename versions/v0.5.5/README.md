# v0.5.5 · 实拍图片与机体位姿

[实时页](http://127.0.0.1:5810/) 在 Windows 本机运行。双击 start_sync.cmd，或在本目录运行 `python monitor.py --open`。需 Windows OpenSSH、Python、Pillow、同级 v0.5.0 的 SSH 配置。狗端需有 ROS 2、Pillow 和已运行的彩色图像、里程计发布器。使用狗端现有环境，Windows 不需要 ROS。脚本通过 SSH 标准输入临时运行，不在狗上安装。

- 默认每秒最多保留一张收到的图片。点击缩略图、滑块或轨迹点查看原图与位姿，点「跟随最新帧」恢复。点重叠时可用滑块精确定位。自适应比例会放大漂移，应查看网格单位。
- 图片、缩略图、frames.jsonl 按会话写入 runs/，不自动清理。仅本地存储，未发送给千问或 VLN。关网页不会停止保存。终端 Ctrl+C 可关闭服务和 SSH。双击 stop_capture.cmd（需 psutil）只断开本目录 5810 服务的采集 SSH，保留存档页面；再次采集前退出旧服务，或用 `python monitor.py --open --port 5812`。按钮和脚本均不控制底盘。
- 读取本次归档用 `python monitor.py --replay sync-20261223-185159-627c8b --port 5811 --open`。回放会校验原图哈希，不连接狗端。测试用 `python -m unittest -v`。

## 对齐方式

以 /camera/camera/color/image_raw 的 ROS 时间戳作为照片时间。狗端对 /utlidar/robot_odom 缓存约 10 秒。两时钟相差约 2593 秒，程序取最近 5 秒里程计消息的本机接收时间与消息头时间差的第 5 百分位，估算当前时钟偏移。camera_stamp 减 offset_s 得到 odom_target。按前后两个时间戳线性插值位置，偏航角走最短角度。gap_ms 是插值区间，nearest_ms 是最近样本距离，均不能当作真实同步误差。无法消除传输延迟、硬件时钟或曝光时间的偏差。

无包围样本、间隔超过 50 ms、时钟异常或抖动过大时，pose 为空，图片保留但不连线。坐标为 odom 系的 base_link，未转换到相机光心。delta 为上一帧机体坐标系的前向、左向位移（米）和偏航增量（度）。distance_m 是有效相邻照片间的平面弦长之和，含静止漂移，且采样可能遗漏弯道。未进行地图定位或运动执行。

本次记录的前 154 张中，首帧缺前置样本，其余 153 张完成估算对齐。前段近静止，后续画面与里程计均有显著变化，不能把整段当作静止标定。
