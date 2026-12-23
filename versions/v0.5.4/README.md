# v0.5.4 · Go2 实时只读遥测

[Windows 本机看板](http://127.0.0.1:5809/) · [离线实测截图](runs/live-test.png)

双击 start_monitor.cmd 或在本目录执行 `python monitor.py --open`。使用 Windows Python、OpenSSH、同级 v0.5.0 的设备配置。主机默认读取 v0.5.0/device.local.json 的 ssh 字段，支持 --ssh 指定已核对主机密钥的设备。密码仅在 SSH 提示时输入。无需开启 VLN、百炼、摄像头或导航客户端。

Windows 将 telemetry_agent.py 经 SSH 标准输入送到狗端 Python 3 运行，不安装文件。狗端加载 ~/wxj/dog_env.sh 和 eth0 的 CycloneDDS 配置，读取现有 ROS 2 话题及 /proc 进程名。采集器没有速度发布、运动 SDK、控制服务调用或运动脚本启动逻辑。不会阻止其他控制源发指令。

| 话题 | 展示 |
|---|---|
| /utlidar/robot_odom | odom 到 base_link 的位置、偏航和速度 |
| /cmd_vel_bridge | 最近收到的期望速度，多个发布者时不能区分来源 |
| /planning/cmd_vel_enable | 收到的布尔状态，未收到时未知 |
| /lf/sportmodestate、/sportmodestate | 底盘速度、运动模式、步态、机身高度和原始错误码，优先低频反馈 |

进程检测覆盖 unitree_driver.py、ros_bridge.py、s2_router.py、utlidar_bridge.py。进程存在、零速样本、SSH 在线均不作为停稳确认。频率是狗端订阅器的接收统计。狗端约每 0.2 秒发一包，浏览器约每 0.22 秒刷新。时龄为设备本地样本等待时间加 Windows 收包后等待时间，不含 SSH 网络延时。单话题超过 1 秒不显示当前值，SSH 超过 2 秒未更新标记超时。状态历史仅在内存中保留，实测样本单独保存在本机 runs 下。

只读服务仅监听回环地址，提供 GET / 和 GET /api/telemetry。与 5808 的历史回放分开，实时数据不参与历史判断。关闭网页不结束采集。自行启动时，用终端 Ctrl+C 结束；若 SSH 断开，退出后重新启动。执行 `python -m unittest -v` 可离线检查断流、缺失值和 HTTP 只读限制。
