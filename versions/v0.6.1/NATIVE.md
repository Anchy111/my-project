# 第十八阶段 · Go2 原生导航决策预览

## 已核对的接口

狗端原程序位于 `~/xfy/InternNav/scripts/realworld/http_internvla_client_traj5.py`。它从启动参数 `--instruction` 接收一条英文任务。运行期间没有接收新指令的 ROS 订阅。新任务应当建立新的操作和推理历史。程序将 RGB JPEG 与 instruction、reset 作为 multipart 发到狗端本地 5803 的 /navigate。首次决策 reset 为真。决策线程与 ROS 回调并行。

原客户端使用 coord 和 router 时，控制链路如下。

| 原客户端输出 | S2 行为 |
| --- | --- |
| /polar_goal，PoseStamped | 机身预测点经里程计旋转平移到世界坐标。路由器交还规划器控制权，向 /move_base_simple/goal 发目标 |
| /polar_decision，String | discrete 动作 1 前进、2 左转、3 右转。路由器暂停规划器，按动作序列执行 |
| /polar_stop，Bool true | 清除待执行目标，使旧动作失效，取消规划、停用输出并请求收零 |
| /traj5_decision | 原始轨迹供观测使用，不代表运动已执行 |

现场 S2 脚本为 `~/wxj/vln_router/s2_router.py`，进程参数确认启用了 coord、world 和 router，里程计为 /utlidar/robot_odom。原客户端默认里程计为 /LIO/odom_vehicle，默认 coord_actions 为 goal，实际接入时必须显式匹配现场。未取得上次导航的完整启动命令。

原客户端默认 back2front 从第 5 点往前选取距离在 0.45 至 2.5 米的候选。纯转向取末点偏航，短弧取首点偏航。没有合适目标时可能产生离散前进。原始脚本默认阈值为 0.5。当前工程预览适配器使用严格大于 0.8 的判定，连续两帧满足才建议停止。S2 首帧超过阈值时原地复核。实际客户端还有等待目标、卡住时回退、停稳取帧及超时逻辑。预览只验证每次新预测的首个意图，没有模拟反馈或实际推进。

## 如何复测

Mac 使用 Python 3.12、系统 OpenSSH 和已核实的 known_hosts。根目录 go2.local.json 格式为 `{"ssh":"USER@HOST"}`，密码由 SSH 终端读取。PC 将工作脚本送入狗端 Python 进程内存。为解决实测 cv_bridge 导入错误，仅对该进程预加载系统 libgomp。客户端原文件由 SHA-256 校验，版本不同须重新审核。不会启动原节点、控制线程或创建运动发布器。

以下命令需要连接 Go2。默认只使用合成数据，不初始化 ROS、读取相机或请求推理。

```sh
python -m nav_planner.native --device go2.local.json
```

Mac 上 119 项测试通过。Go2 合成回归 93273f314a36 验证世界目标、左右转、短距离回退、第一次高停止概率与第二次高概率停止。事件位于 runs/v0.6.1 下对应的 events.jsonl，数据不提交。

可选在线预览会订阅 RGB 与里程计，向狗端 5803 对应的 VLN 实例发送现场照片，重置推理历史。先核实狗端隧道的服务端和独占情况，获得图像上传授权。通过狗端 /frame 读取 ts，缓存为空时填 empty。Mac 和狗端的 localhost 可能指向不同实例。不要用另一实例的缓存时间。预览不调用千问。

```sh
python -m nav_planner.native --device go2.local.json --instruction "go to the brown wooden door and stop before entering it" --allow-upload --exclusive --expected-ts "$ts" --frames 2
```

PC 的 request_for 校验输入，preview 以 operation_id 记录同一轮反馈。狗端 observe 使用项目 Traj5 客户端，取时间相近的 RGB 和位姿样本，未做精确插值。Preview.decide 调用原客户端 _execute_waypoints 并截获目标、离散动作和停止意图。预览帧数 1 至 30，仅限制采样次数。结果为 stop_candidate 或 preview_limit。子进程失败、回执缺失、乱序及超时均不算成功。在线预览尚未现场验证。

## 接入实际执行前

保留第十七阶段 walk 用于历史回归。第十八阶段不调用 walk，不裁剪到 0.30 米，不消耗旧任务的 0.60 米预算。环境感知和避障由狗端下层负责。后续导航操作应绑定任务编号，提供执行方进度、取消、超时、失联和排他控制。原客户端 shutdown 在 coord 模式不会发送 /polar_stop，finished 也不会让 rclpy.spin 自动退出。必须先阻止迟到的推理重发目标，再请求 S2 停止，确认路由状态与连续静止，取新照片后交千问验收。预览日志不可作为停稳或到达凭据。
