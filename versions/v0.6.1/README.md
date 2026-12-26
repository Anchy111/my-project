# v0.6.1 里程计、千问与 VLN

[版本总结](SUMMARY.md) · [下载 HTML 离线演示](demo.html)

## 第二十阶段 · 受监护的 S2 直道联调

当前 VLN 停止条件为连续两帧 stop_prob > 0.8。等于 0.8 不计入，且清零连续计数。以下历史实测和旧阶段说明保留当时的判定标准。

入口为 nav_planner.s2，复用 LiveEndpoint、TaskManager、Traj5、Go2 SSH 服务、原生选点函数和终点看板。只接原客户端的世界坐标候选，不启动原生客户端线程。直道模式不执行离散回退或大角度绕行。原地微调沿用独立工具。仅在明确授权下启用 --allow-s2、--online、--allow-upload、--exclusive，并指定 --device、--expected-ts 和 --port。Ctrl+C 或运行目录 CANCEL 请求取消，现场遥控接管优先。

每次停稳使用最新一帧，首次停止概率严格大于 0.8 先原地取新证据，连续两次才交千问。世界坐标目标由狗端原客户端选择，检查前方直道范围和决策位姿，通过 /polar_goal 发送，监听 /navigation/mode 与里程计，停止通过 /polar_stop。PLANNER 仅表示路由状态。每轮最多四次预测，一次上层纠错。目标容差 0.35 米，8 秒超时或 3 秒未达 0.10 米时中止，不自动重新启动。

- 38fc9a366e19 首版静止双帧触发停止，千问要求左转 15°，实际复拍左转 11.07°，复验仍偏远且门外证据不足。
- 5672451a7bc3 导入失败，未发布目标。修复 LD_PRELOAD 条件，已加入回归。
- 851e6ee1eee9 首帧停止概率 47.34%，P5 约前 1.65 米、右 0.12 米。S2 返回 PLANNER，2.80 秒时前移 6.08 厘米。3 秒时进度不足触发停止，未到达。原轮次无 STOP 回执记录。独立静止复查见同目录 followup/index.html。执行前与延迟复查间净位移约 7.9 厘米，不能当作精确停距。之后已修改异常流程，尝试记录 STOP、停稳和新帧再报错，尚未真机验证。下一步比对 S2 启动延迟、速度反馈和原生候选回退策略，禁止把中止计为到达。

## 第十九阶段 · 真实终点验收与接管记录

复用 nav_planner.live_endpoint 与原实时看板。第十八阶段在线预览 d1f0e4da6b08、34f32b73252e 均在第二帧得到停止建议，未发布动作。第十九阶段 f8b91ddee6d7 停稳复拍时收到 remote_override，任务中止。操作者调整并确认遥控回中后，新任务 cffacde5663d 的两帧停止概率为 82.56% 和 76.77%。停稳取证后千问以第 4 帧判定 ARRIVED、CENTER，任务 accepted。未发运动指令。该判断仅为当前视角的模型验收，没有验证从远处自主行走、距离真值或运动后纠错。

查看 runs/v0.6.1/<运行号>/index.html。实时页面增加逐帧停止概率、P5 预测、接管与转向实测提示。下次从目标尚未满足的起点验证 S2 导航执行、取消和停稳取证。保留原生预览与第十六阶段验收，勿用旧 walk 代替 S2。

## [第十八阶段 · 原生决策预览](NATIVE.md)

入口为 nav_planner.native。下文第十七阶段的距离预算仅适用于旧实验。

## 第十七阶段 · VLN 短程执行和任务生命周期

入口为 `nav_planner.walk`。本阶段仅面向现场有人监护的平坦直道。PC 从真实 traj5 输出选择机身坐标中的短程目标，狗端复用原有 ROS 速度桥和驱动，申请控制权后按里程计跟踪短段。没有向全局规划器下发可持续执行的远端目标。暂不支持绕障、任意转弯、楼梯或无人值守。

### 生命周期

1. 检查独占推理缓存，采集起点照片、里程计与机身点云。每次新导航首帧重置 VLN，段内保留历史。停止概率连续两次达到 0.5 才记为停止建议。前两帧不一致时在原地追加观测。
2. 只读模式或近区受阻时只做千问现场观察，记录 `walk.inhibited`。不把现场观察当作终点通过。执行模式仅在允许的前向角度内选择轨迹点，目标每段最多 0.30 m，整次任务最多 0.60 m。实际位移受地面和收零延迟影响。
3. 任务管理器把预测帧与操作绑定。狗端复核决策位姿、控制权、遥控、雷达、传感器与 SSH 心跳。低速跟踪时上报 `walk.progress`，收零后等待连续静止并复拍。雷达检查只提供额外拦截，不能证明通道可通行。
4. 区分 VLN 停止建议与短段限额。段末重新推理并用新帧验收。千问最多选一次纠错，可以在剩余预算内重导航、选择一次原地 ±15° 微调或保持静止。缺少停稳和新证据不能通过，阻断后不会自动恢复。

### 操作

沿用第十六阶段的设备配置、模型环境变量和缓存时间戳读取方式。以下命令限定只读现场测试，真实模型会收到照片并可能计费，要求 5803 独占。不要把密钥或实拍归档提交到仓库。

```powershell
$ts = python -c "from nav_planner.traj5 import exchange, stamp; t=stamp(exchange('/frame')); print('empty' if t is None else repr(t))"
python -m nav_planner.walk --online --exclusive --allow-upload --device versions/v0.5.0/device.local.json --expected-ts "$ts" --port 5848
```

行走分支由显式开关 `--allow-walk` 控制。只在具备净空、无其他客户端、已确认遥控接管与现场监护的测试场地使用。运行中按 Ctrl+C 或在当前运行目录创建 `CANCEL` 文件请求取消。模型调用可能要等待返回，运动通道有独立心跳。取消不等于已停稳，紧急情况由现场遥控接管。UI 只读，无运动按钮。

### 当前证据

运行 `ae06d2a59f78` 使用现场照片、里程计、雷达、真实千问和真实 VLN，开启只读模式，近区检查同时报告障碍。没有发送运动命令。行走、取消、重导航、复验由 `tests/test_walk.py` 离线测试覆盖。现场短程行走和行走后复验仍待验证。

## 第十六阶段 · 真机终点验收与一次纠错

入口为 `nav_planner.live_endpoint`，模型提示与目标见 [live_endpoint.json](live_endpoint.json)。任务管理器负责轮次和操作编号，PC 适配器复用 SSH 连接，每次狗端服务只执行一个操作。实时页只读。千问只能使用本次提供的工具。

1. Go2 静止取景，按采集顺序把同步照片送入独占的真实 traj5。初始英文指令固定，首帧重置历史，后续帧保留历史。每轮最多 8 帧，连续两帧停止概率至少 0.5 才进入验收。预测轨迹不会驱动机器狗。
2. 停止建议后再用两帧现场观测核对静止，发送新照片、位姿和任务记忆给千问。常规目标要求门型、门外近旁与朝向均匹配。独立朝向实验只验收门外对准，仍报告远近。
3. 若需要纠错，千问可调用 `restart_navigation`、`turn_relative` 或 `stop_motion`。重导航须保留木门和门外停止约束，新措辞通过校验才进入第二轮推理。暂缓不会向狗端发动作。没有开放前进工具。
4. 真机转向仅接受一次 ±15°。狗端对比决策帧与新位姿，时间间隔须小于 50 秒，偏航变化小于 2°，平移小于 3 cm。通过第十五阶段的现场检查后申请控制权，转向、收零、确认停稳，再采集新照片。复验使用首次验收帧与停稳后新帧，转动量用动作前后同一会话的里程计计算。复验未通过也不补转。

### 运行与复盘

先按第十五阶段配置设备、SSH、百炼环境变量。PC 需要独占的 5803 隧道，服务使用 traj5。以下 PowerShell 示例启用真实模型，向千问发送现场照片及位姿，会产生费用并重置 VLN 历史。确认独占后才运行。默认不开放运动权限。保留字符串形式的缓存时间戳以避免精度损失。

```powershell
$ts = python -c "from nav_planner.traj5 import exchange, stamp; t=stamp(exchange('/frame')); print('empty' if t is None else repr(t))"
python -m nav_planner.live_endpoint --device versions/v0.5.0/device.local.json --online --allow-upload --exclusive --expected-ts "$ts" --port 5843
```

追加 `--alignment-only` 选择朝向实验。仅在现场确认净空、站立稳定、遥控接管、无其他导航或运动客户端后，显式追加 `--allow-turn` 才会开放原地转动。每次启动都是独立任务。浏览器访问本机对应端口，展开时间线可查看每次模型请求、工具参数、反馈和记忆，图片以帧号和摘要关联。退出后打开本机 `runs/v0.6.1/<运行号>/index.html` 离线复盘，无须重连硬件。

### 现场结果

| 运行号 | 条件 | 结果 |
|---|---|---|
| 5074db9908f6 | 初始视角 | 千问判定到达，无动作。没有独立测距真值 |
| c14d17f99b5d | 门在右边缘 | 8 帧未连续建议停止，未触发验收 |
| 20e8c5d5d37b | 接近木门且对准 | 千问判定过远并重导航。换用 walk to 后 8 帧未连续建议停止，未行走 |
| c3e47a881b16 | 朝向验收 | 千问漏报 approach，校验中止。后续已在提示中明确完整字段 |
| 0752081f6f53 | 朝向验收 | 千问调用右转 15°，收零时右转 10.71°，停稳复拍时为 7.80°。复验仍偏右，未通过 |

两种目标的验收条件不同。以上记录只说明现场样例中的工具行为，不能据此估计自主导航成功率。离线测试使用 `python -m unittest discover -s tests -p "test_live*.py"`。

## 第十五阶段 · Go2 单次微调与双帧复核

PC 端 `nav_planner.live_turn` 管理一次任务，`go2_adapter` 复用运动工具的 Command，通过已验证主机密钥的 SSH 通道启动本目录的 `go2_service.py`。服务在 Go2 本机使用现有 ROS 2 环境，随会话退出。PC 无须加入 ROS 域。无需重启一键脚本。UI 仅提供 GET 查询。

### 静止对照

PC 安装 Paramiko，准备本地设备 JSON，字段 `ssh` 形如 `user@host`，事先核对 SSH 主机密钥。狗端沿用现有相机、里程计、rclpy、Pillow 和宇树消息包。以下命令仅采集，不请求千问。

```powershell
python -m nav_planner.live_turn --online --device versions/v0.5.0/device.local.json --serve
```

设置本地环境变量 `DASHSCOPE_API_KEY` 并追加 `--allow-upload` 会向百炼发送两张现场照片、同步位姿和相对变化，可能产生费用。打开 http://127.0.0.1:5838/ 查看交互。退出后可直接打开 `runs/v0.6.1/<运行号>/index.html`。事件使用 schema v1，请求图片以帧号和 SHA-256 标识。照片与报告仅保存在本地运行目录。

### 真机边界

普通启动只读。显式开关 `--turn-left` 或 `--turn-left-15` 请求一次 15° 左转（0.50 rad/s，13° 开始收零，超时阈值 1.05 秒）。保留 `--turn-left-8` 用于对照（0.42 rad/s，6° 收零，阈值 0.48 秒）。现场需确认遥控接管、净空、站姿、独占控制和底盘正常。服务通过 S2 的 `/polar_stop` 取消规划，观察到速度输出后等待静默，结束后不自动恢复旧目标。心跳超时、反馈异常或接管会中止操作。软件收零不能替代现场急停。

[宇树 SDK 仓库讨论](https://github.com/unitreerobotics/unitree_sdk2_python/issues/175) 中经人工复核的回复指出，Go2 V1.1.6 起 `SportModeState.error_code` 也用于状态机编号，100 对应 Free Walk，1002 为锁定站立。本机未独立读取固件版本。此实验仅支持持续为 100 的现场配置，同时检查遥控输入、站高、里程计和速度等条件。其他编号均不执行，不自动切换模式。

停稳后重新获取时间戳晚于停稳确认的照片，使用里程计时钟偏移估算及插值。仅在两帧齐全、反馈有序时向千问请求复核。千问没有运动权限，不自动重试。任务完成表示复核流程结束，效果以模型判断及传感器记录为准。

### 验证范围

静止对照间隔约 2.07 秒，偏航变化 +0.035°。首次目标 8°，收零时 +4.74°，因收零期间暂停回调超过数据有效窗口而中断。跨会话补拍间隔约 44 秒，偏航差 +4.54°，千问认可方向，无法确认连续停稳。已改为发送零速时持续处理传感器回调。

第二次目标 15°。收零时 +12.90°，停稳反馈 +12.20°，两张同步照片间 +12.17°，前移 0.90 cm、左移 0.75 cm。千问判定未达到目标角度。机身里程计不足以判断是否实际迈步。没有补转。离线测试运行 `python -m unittest discover -s tests -p test_live_turn.py`。

## 第十四阶段 · 终点自主选择重新导航或微调

在含 nav_planner 的工程目录使用 `nav_planner.loop --motion-choice`。沿用第十阶段真实 VLN、千问视觉验收和自主记忆检索。第十四阶段把[模拟运动工具](../../nav_planner/motion_tools.py)接入[终点纠错流程](../../nav_planner/recovery.py)，不向机器人发指令。途中监督和轨迹审核都关闭。原有默认模式和第十一阶段的 --free-correction 仍可独立使用。

### 运行和复盘

离线测试使用合成数据。复盘需要第九阶段两份本机照片和里程计归档，以及本次运行日志，另存报告，不调用模型。

```powershell
python -m unittest discover -s tests -p test_recovery.py
python -m nav_planner.loop --review f6e8cf1d0dff
```

在线调用会向付费千问发送目标、历史记忆、所选照片、里程计和工具回执，向独占 traj5 发送实拍与英文指令。需要 DASHSCOPE_API_KEY、本机 5803 隧道、A/B 归档、图片使用权限及已关闭的运动客户端。先确认服务独占、缓存归属，再替换带引号的时间戳。每轮导航首帧重置推理历史。

```powershell
python -m nav_planner.shadow --check
python -m nav_planner.loop --online --allow-upload --exclusive --expected-ts '替换为核实后的值' --motion-choice --serve 5837 --open
```

### 决策和状态

VLN 连续两次停止概率达 0.5 后，用后续归档帧模拟停稳，再取更新的实拍验收。通过则结束，缺证据则仅补图。仅第一次判定 TOO_FAR 或 WRONG_TARGET 时启用四个纠错工具。千问同时读取验收图、本组首帧、当前里程计位姿、相对变化、历史指令和验收结论，无固定纠错候选列表，不提供 VLN 预测轨迹。两组使用相同[提示词与限额](recovery.json)，每个任务最多一次纠错、两次验收。

|选择|参数与副作用|后续|
|---|---|---|
|restart_navigation|instruction 和 reason。英文须不同于原指令，保留棕色木门和门外停止要求|queued 表示登记，随后将新指令提交真实 VLN，按剩余归档重新推理。有停止建议、模拟停稳及新帧才允许复验|
|turn_relative|angle_deg 和 reason。正左负右，非零且不超过 30°|以验收帧位姿为起点模拟转向，回执后进入 awaiting_observation|
|move_forward|distance_m 和 reason。大于 0，最多 0.25 m|模拟前进，回执后进入 awaiting_observation|
|stop_motion|reason。停止模拟，位置不变|以 stopped 结束，不标为到达|
|不调用|文字说明|以 held 暂缓|

任务管理器校验微调的来源操作、当前帧和独立操作编号。多动作、错误目标、失效操作或越界值均阻断。模拟调整后没有与动作匹配的真实新观测，不拿旧图复验。awaiting_observation 是本次回放的终态，尚不支持在线续接相机。回执复核不再注册工具。

日志沿用 schema v1 和 traj5_replay，experiment.started 中 correction_mode 为 motion_choice。按 task_id、operation_id 和 correlation_id 对照 planner.completed、tool.requested、tool.completed、motion.requested、motion.completed、motion.stopped、feedback.completed 及导航反馈。看板可切换任务、定位工具结果、查看千问实际请求与原图、对比微调前后位姿。

### 本机实测 f6e8cf1d0dff

两组首次指令均为 `go to the brown wooden door and stop before entering it`。

|场景|首轮验收|千问选择|结果|
|---|---|---|---|
|A 门在正前方|#4 过远|move_forward 0.25 m|模拟 x 从 −0.4285 到 −0.1785 m，y 从 −0.0276 到 −0.0255 m，偏航保持 +0.48°。无新实拍，待观测|
|B 门偏左、正前方为柜体|#12 过远|restart_navigation|#13–15 重新推理，#16 模拟停稳，#17 复验仍过远，以 unresolved 结束|

B 组实际指令为 `turn left slightly, move forward to the brown wooden door and stop before entering it`。三次预测末点相对偏航为 +89.34°、+37.08°、+15.96°，停止概率为 33.81%、55.74%、55.50%。这些是模型预测，未执行真实纠偏。A 组选择的是模拟上限，不代表实际可通行距离。

共 7 次 VLN 推理、18 次千问回复、35,203 tokens、14 次成功工具调用、44 条记忆、184 条事件。单次两组回放验证了自主分支选择，不足以证明选择稳定或实机已到达。

## 第十三阶段 · 统一运动工具与模拟位姿微调

本阶段是独立实验。默认导航、终点验收和纠错流程均未添加轨迹审核。入口 `nav_planner.adjust` 只实例化内存模拟器，没有狗端连接、真实执行选项或运动 SDK。看板只能查看事件和回放。

### 输入与执行

使用 [adjust.json](adjust.json) 中的目标、提示词、模拟动作限额和三组条件。固定第九阶段 B 组第 5 张图片（全局 #13），检查原图 SHA-256 和连续里程计。三个任务各自从原始位姿开始，不共享决策或记忆。A 只使用图片和里程计，B、C 使用两条不同英文指令各自重置真实 traj5。每次只预测一帧。

千问收到相同目标、彩色图、里程计位姿和组内首帧至当前的相对变化。B、C 额外附带五个机体坐标点和停止概率。送给千问的偏航统一为度，正左负右。全局里程计 yaw 不能直接表示目标方位。千问看不到实验标签、英文指令或程序的方向判断。它可以不调用工具，也可以请求一次模拟动作。只有正式函数调用经过参数校验才执行。回执以 tool 消息返回千问，复核请求不再注册工具。

### 工具与模拟执行器

[统一接口](../../nav_planner/motion_tools.py) 由 [实验编排器](../../nav_planner/adjust.py) 调用。所有工具都要求非空字符串 reason，说明动作依据。以下限额只用于本次平面模拟。

|工具|附加参数|模拟副作用|
|---|---|---|
|turn_relative|angle_deg，非零，范围 −30 到 +30 度|相对转向，正左负右，更新 yaw 并归一到 [−180°,180°)|
|move_forward|distance_m，大于 0 且不超过 0.25 米|按当前 yaw 更新 x、y，朝向不变|
|stop_motion|无|同步返回模拟停止，保持当前位姿|

例如 `turn_relative` 的参数可为 `{"angle_deg":25,"reason":"门位于左侧"}`。Limits.parse 将调用转为 Command，SimulatedMotion.execute(operation_id, command) 返回动作名、编号、前后位姿与状态。同一模拟会话重复提交相同编号和命令时返回原回执，不重复积分。编号冲突、未知工具、额外字段、非有限数值、越界值和同轮多动作请求均会拒绝。工具回执含 simulation=true、motion_sent=false 和 new_observation=false。模拟器不预测障碍物、动力学或新相机画面。

事件使用 schema v1、mode=motion_trial，每组有独立 task_id。通过 model.prepared 核对请求和图片摘要，tool.requested、tool.started、tool.completed 或 tool.failed 跟踪动作。预测与工具回执写入任务短期记忆。adjusted 仅表示完成模拟位姿更新，stop、no_call、rejected、blocked 分别表示模拟停止、未调用、拒绝和实验中断。

### 运行与复盘

在包含 nav_planner 的目录执行。离线测试使用合成响应。复盘需本机日志及原始 B 组同步归档，创建新的 HTML，无网络请求。

```powershell
python -m unittest discover -s tests -p test_adjust.py
python -m nav_planner.adjust --review 48607ac83426
```

在线运行需本机 5803 隧道和 DASHSCOPE_API_KEY。先确认允许上传归档、运动客户端关闭、VLN 可独占。每条 VLN 指令重置服务器历史。千问会接收图片、位姿和可选预测、工具回执并产生费用。核实缓存后替换引号内时间戳。

```powershell
python -m nav_planner.shadow --check
python -m nav_planner.adjust --online --allow-upload --exclusive --expected-ts '替换为核实后的值' --serve 5836 --open
```

### 本机实验 48607ac83426

|组|VLN 输入与末点相对偏航|千问选择|观察|
|---|---|---|---|
|A|不提供预测|左转 25°|根据画面选择左转|
|B|approach the brown wooden door and stop before entering it，+64.53°|左转 25°|五点偏航为正，千问误述为向右|
|C|turn left, go to the brown wooden door and stop before entering it，−113.03°|左转 25°|千问指出目标向左、预测向右|

三次模拟偏航均从 −33.67° 变为 −8.67°，位置保持不变。共 2 次真实 VLN、6 次千问回复、8,458 tokens、3 次工具调用和 38 条事件。三组动作相同，不能确认工具调用是由轨迹冲突触发，也没有证据证明 25° 能对准目标。保留为可选研究问题，不作为主线前置条件。

## 第十二阶段 · 固定单帧方向对照

从含 nav_planner 的目录运行，上游仓库为 `v0.6/`。[direction.json](direction.json) 固定 B 组第 5 张实拍，即上轮纠错首帧 #13，绑定 JPEG 摘要、三条英文指令和客户端参数。使用归档位姿，不接 ROS 或运动，不调用千问。两轮分别按左、直、右和右、直、左提交，每次单独重置 VLN 历史。逐条核对服务器 /frame 回读的图片、指令、决策、距离和角度。看板为只读，约每 250 ms 更新一次，支持切换轮次、展开 5 个坐标点及逐条请求记录。

离线测试用合成响应。重建本机报告需要原始归档和实验日志，不访问服务器。

```powershell
python -m unittest discover -s tests -p test_direction.py
python -m nav_planner.direction --review 90cadd6072c4
```

在线执行前先确认本机 5803 隧道、服务器独占、运动客户端关闭、允许上传固定图片。确认缓存归属后替换带引号的时间戳。每次运行向真实 VLN 上传同一张图片六次，改变服务历史。缓存变化或请求异常即中止。

```powershell
python -m nav_planner.shadow --check
python -m nav_planner.direction --exclusive --allow-upload --expected-ts '替换为核实后的值' --serve 5835 --open
```

### 本机实验 90cadd6072c4

|指令|末点前向 x（m）|末点左向 y（m）|相对偏航 ψ|停止概率|客户端分支估算|
|---|---:|---:|---:|---:|---|
|turn left, go to the brown wooden door|0.121|−0.136|−109.6°|3.51%|原地右转 60°|
|go straight to the brown wooden door|0.088|−0.131|−111.2°|14.51%|原地右转 60°|
|turn right, go to the brown wooden door|0.102|−0.166|−106.9°|1.97%|原地右转 60°|

同一条指令换顺序后，各点轨迹、停止概率和模式完全一致。直行明确使用 go straight，三组均省略旧实验的门外停止后缀。指令影响了数值，但在这张图上未形成三种不同转向。两轮复测共用一张照片，不能据此估计模型在其他场景的准确率。

### 坐标和客户端分支核对

- 服务器参考文件 test_server_traj5_viz.py 中 _build_response 直接返回模型的五点和 ψ。六次实测用 d·cos(φ)、d·sin(φ) 还原 x、y，最大位置误差约 6.70×10⁻⁹ m，ψ 与 waypoints 的第三列一致。额外核对最后一条左转缓存，按服务声明的通道布局用 atan2(sin_psi, cos_psi) 复算五个偏航，误差小于 7×10⁻⁸ rad。原始通道只核对了最后一次请求。本机记录为 left-cache-check.json。
- 只读核实狗端 http_internvla_client_traj5.py 与转移包参考脚本 SHA-256 一致，为 `18599f3dfaaca3fc05ba982ee03ff0313e4a0d99849e8c6058f46edd9ebbd6fe`。按 _execute_waypoints 和 _execute_turn_chain 离线估算，五点最大半径小于 0.20 m 时直接采用 P5 偏航，正左负右，限幅 60°、按 15° 量化。这六次都满足该条件，未走位置目标分支。未向机器人发送任何动作。
- 普通位置目标的坐标换算为 `X = X0 + cos(a)·x − sin(a)·y`、`Y = Y0 + sin(a)·x + cos(a)·y`，目标朝向为 `wrap(a + ψ)`。归档偏航 a 由度转弧度。五点均做了投影与逆变换核对，往返最大误差小于 3×10⁻¹⁷ m。现场实时姿态、下游路由和实际运动未验证。
- 事件沿用 schema v1，mode 为 direction。direction.input 绑定图片与配置，direction.preflight、direction.requested、direction.predicted、direction.checked 共享每条请求的 operation_id，最终为 direction.finished 或 direction.failed。

## 第十一阶段 · 视觉自主纠错

第十阶段入口保持原行为。加 `--free-correction` 后，首次规划仍用原候选列表，纠错请求不含 allowed。[纠错提示词](correction.json) 定义英文动作语法，千问根据当前帧和任务首帧、历史指令、最新验收结论及相对运动组合新指令。两张纠错照片由程序自动附带，与终点验收时千问主动调用 get_frame 分开记录。位移单位为米，偏航变化为度，均不代表与目标的真实距离。

只支持本组单扇门任务。校验器允许可选的左右转向、接近棕色木门及门外停止。保留原始回复，统一大小写和标点，转向短语紧接的 and 可规范为逗号。换目标、附加动作、重复原指令、丢失停止条件时不重启。校验通过只能说明指令格式和目标符合要求，模型的预测方向需要单独核对。

### 复现

从包含 nav_planner 的目录运行。以下两条命令不访问模型。复盘需有本机日志和第九阶段两组原始同步归档，报告保留首次 B 组被拦截的记录。

```powershell
python -m unittest discover -s tests -p test_correction.py
python -m nav_planner.loop --review 0986c9f901fe 513225ec1fff
```

在线运行会向付费千问发送任务记忆、照片与相对位姿，向真实 traj5 发送照片和英文指令。确认授权、运动客户端关闭并独占实例后，先检查服务和缓存归属，再替换带引号的时间戳。可附加 `--case B` 单独新建 B 组任务。首帧重置历史，模拟停稳，无运动。

```powershell
python -m nav_planner.shadow --check
python -m nav_planner.loop --online --allow-upload --exclusive --expected-ts '替换为核实后的值' --free-correction --serve 5832 --open
```

### 实测结果

两组首次指令均为 `go to the brown wooden door and stop before entering it`。系统传给千问的纠错照片依次为 A 组 #4、#1 和 B 组 #12、#9，组内首帧至验收帧偏航变化分别为 +0.04°、−0.08°。两组首轮均判定过远。

|任务|真实 VLN 收到的纠错指令|纠错后停止概率|最后状态|
|---|---|---|---|
|A|move forward to the brown wooden door and stop before entering it|60.91%、58.13%|再次建议停止，千问复验仍判过远|
|B 补跑|turn left, go to the brown wooden door and stop before entering it|11.76%、28.54%、32.59%、37.48%、33.55%、37.57%、39.79%、47.56%|片段结束，未触发第二次停稳及验收|

B 首次输出使用 turn left and go to，旧校验器只接受逗号，因此在发图重启前拦截。修正连接词处理后重新运行 B，千问再次使用相同措辞。按本机转移包的参考客户端约定，正偏航向左。B 纠错后 8 帧的第 5 个预测点偏航均为负值，与左转要求相反。看板展示每帧预测，不将其作为实测运动或到达依据。尚未定位差异来自模型、坐标约定还是部署实现。

合计 247 条事件、20 次千问请求、33,336 tokens、16 次真实 VLN 推理、11 次成功记忆工具调用。统计含被拦截的首次 B 组。归档不会因指令变化而改变，不能由此评价真实纠偏成功率。

## 第十阶段 · 真实推理、模拟停稳、千问验收与自动纠错

从含 nav_planner 的工程目录运行。上游目录为 `v0.6/`。本阶段只读第九阶段的两组本机归档，不连接狗端，不调用运动 SDK。保留第八阶段的任务内记忆、按需取图与验收策略，关闭途中监督。线上有两个实际外部服务，图片和里程计来自原采集时刻，停稳反馈由程序模拟。

### 运行与复盘

离线测试使用合成输入。复盘需要本机原始日志和两份归档，不发网络请求，输出新目录的 HTML。

```powershell
python -m unittest discover -s tests -p test_loop.py
python -m nav_planner.loop --review fdb37c1dda25
```

在线实验读取 [loop.json](loop.json) 指定的 `runs/go2-aa059fd7f4` 和 `runs/go2-live-9b`。按配置顺序给图片分配全局编号，A 为 1–8，B 为 9–20。目录沿用第九阶段的同步格式。Qwen 使用 DASHSCOPE_API_KEY，产生费用，接收目标、任务上下文、验收照片、相对里程计和主动选取的历史照片。traj5 通过 5803 接收推理帧与英文指令。确认有权上传，运动客户端关闭、实例独占后再执行。检查缓存归属并用带引号的实际时间戳或 'empty' 替换占位符。每次新指令的第一帧都会重置推理历史。

```powershell
python -m nav_planner.shadow --check
python -m nav_planner.loop --online --allow-upload --exclusive --expected-ts '替换为核实后的值' --serve 5831 --open
```

### 交互规则

1. 每组单独创建任务。千问从允许的三条指令中选择，程序检查木门目标和门外停止约束。
2. 依次输入真实图片，核对服务器回读结果。连续两帧停止概率 ≥ 0.5 后结束本轮。没有停止建议、缓存冲突或剩余帧不足均不能验收。
3. 下一帧标记模拟停稳，检查与上一帧的相对运动。再取更新的一帧给千问。记忆工具只能读本组、当前证据之前的照片。千问可选择不调用工具。
4. 验收通过即结束。证据不足时只补一帧。判定过远或目标不符时由千问在其余两条指令中选择，再用后续图片启动一轮真实推理。延用每组最多两次验收的限制，不循环重放。未通过记为 unresolved，缺证据记为 insufficient，异常记为 blocked。
5. 看板顶部切换任务，点轮次和帧号定位 VLN 输入与五个预测点。中间区分默认发送、主动检索和本地保留的记忆。右栏查看各次提示词、照片、工具返回、用量和千问回复。日志采用 schema v1、mode=traj5_replay，navigation.prediction 为模型输出，robot.stopped 的 simulation=true 表明停稳为模拟。

### 本机实测 fdb37c1dda25

两组均从 `go to the brown wooden door and stop before entering it` 改成 `approach the brown wooden door and stop before entering it`。千问的选择受候选列表约束，本轮没有开放自由转向指令。

|任务与轮次|真实 VLN 停止概率|模拟停稳帧|验收帧|千问与系统判定|
|---|---|---|---|---|
|A 首轮|66.45%、63.79%|3|4|TOO_FAR|
|A 纠错|60.30%、50.84%|7|8|TOO_FAR|
|B 首轮|54.36%、62.25%|11|12|TOO_FAR|
|B 纠错|47.28%、54.33%、54.14%|16|17|TOO_FAR|

共 9 次 VLN 推理、20 次千问回复、36,108 tokens、15 次成功工具调用、53 条记忆和 211 条事件。两组都按上限结束，状态为 unresolved。A 的两次验收各主动调取 #1，B 的两次各调取 #9。归档内每组视角基本静止，纠错无法改变后续图片。该实验验证了两次重规划和重启流程，无法证明纠错能让机器人更接近目标。

## 第九阶段 · 真实 traj5 推理，不接运动

从包含 nav_planner 和 nav_replay 的工程目录执行，上游仓库为 `v0.6/`。未传参数只显示帮助。第八阶段及更早的验收实验仍使用模拟 VLN。

1. 独立的只读采集程序写出 v0.5.5 格式的同步目录。每帧先写入 `000001.jpg` 等原图，再向 `frames.jsonl` 追加一行。每行须含从 1 连续递增的 id、image、sha256、递增的 camera_stamp、reason 为 estimated、pose 的 x/y/yaw（米、米、度）。建议保留 gap_ms、received 和坐标系信息。采集进程和历史照片不随 v0.6 发布。
2. 仅在运动客户端关闭且独占 traj5 实例时运行推理。先建立本机 5803 隧道。检查缓存归属后复制检查输出中的带引号时间戳，PowerShell 会截短未加引号的小数。空缓存才用 empty。首帧重置服务历史，后续逐帧延续。时间戳核对不能替代服务独占。
3. 示例使用预置英文指令，照片只发到隧道指向的 VLN。加 `--online` 会调用付费千问一次做纯文字规划，需要 DASHSCOPE_API_KEY。加 `--follow` 会从第一帧按序读，等候尚未写完的下一行最多 20 秒。已有积压时不会跳到最新帧。

```powershell
python -m unittest discover -s tests -p test_shadow.py
python -m nav_planner.shadow --check
python -m nav_planner.shadow --archive runs/go2-aa059fd7f4 --frames 8 --exclusive --expected-ts 'empty' --serve 5829 --open
```

任务管理器记录规划、指令校验、模型就绪、逐帧预测、记忆和推理结束事件。每帧核对回读图片、指令、决策与服务器时间。出现异常即中止，不自动重复 POST。停止概率连续两帧达到 0.5 时结束推理，否则到帧数上限结束。两种结束均不生成停稳或到达事件，不触发终点验收或纠错。网页只读，退出服务后可打开对应的 index.html。

### 两轮联调记录

第一轮由真实千问选择 `go to the brown wooden door and stop before entering it`，第二轮复用同文预置指令。图片来自两次静止采集，中间由现场人员调整视角。每轮均只发送前两帧。

|视角|采集合格帧|停止概率|推理请求往返|结论|
|---|---:|---|---|---|
|木门靠近中央|8|66.45%、63.79%|1594、250 ms|停止建议|
|木门在最左边|12|54.36%、62.25%|188、234 ms|停止建议|

第二轮首次因命令行时间戳精度损失在上传前中止。核对首轮缓存图片后重新运行，边采集边读取，首张读取时已在 PC 等待 7.55 秒。两次只验证双帧推理与停止建议，未验证长序列、实时跟随延迟达标或导航成功。

本机可用原始日志及图片离线重建报告，不会调用模型。下列路径只对应本机实验。

```powershell
python -m nav_replay.review dd7c45d92e3e --shadow-archive runs/go2-aa059fd7f4
python -m nav_replay.review 66c92f5e3ef5 --shadow-archive runs/go2-live-9b
```

## 当前记忆范围

第七阶段的 --memory 入口已将首次规划、模拟执行、停稳取证、验收与纠错接入同一任务记录。每个任务从空白记忆开始。旧实验入口保留原行为，途中巡检关闭。events.jsonl 和本地 HTML 用于复盘，未自动检索历史任务。--resume 与 --recheck 不用于第七阶段。

|入口|本地记录|千问可见内容|
|---|---|---|
|第八阶段自主检索|继承统一任务，增加历史帧索引、工具参数与结果、模型笔记|验收默认只给当前照片和四类记录。千问按需请求本任务的额外记录和历史照片|
|第七阶段统一任务|按来源记录目标、计划、指令、执行与停止反馈、相对运动、模型观察、验收决定、纠错和最终状态|按阶段选取任务内记忆，仅验收附当前单图。每次实际请求可在右栏展开|
|规划工具会话|write_log 追加本次模型笔记，工具参数与结果记入事件|当前对话累计消息和工具结果，get_history 返回最近 10 条笔记与模拟操作编号|
|可选途中巡检|当前模拟状态、模型笔记、上批反馈、图像与运动事件|每批新图和运动估算、目标、状态、最近 2 条笔记、上批工具结果与最多 300 个字符的上批回复|
|第六阶段终点验收|每个场景单独建立 history，首次为空。每次追加帧号、程序判定、门型匹配、远近、门外状态、可见属性及理由|系统提示、目标、当前帧号和一张照片、相邻及近期相对运动、本场景已有验收摘要。没有上一张照片、途中笔记或上轮下发指令|
|第六阶段纠错|记录验收摘要、旧指令、新指令与校验结果|纠错提示、目标、上一条指令、本次验收摘要和允许的英文指令选项，不发图片|

第六阶段复盘可在事件详情中核对 verifier.requested 和 planner.requested 的 prompt、context、frames。model_verdict 是千问原始判断，verification.decided 中的 verdict 是程序处理后的判断。运动冲突检查不会额外请求模型。

## 第八阶段 · 记忆工具与自主检索

从仓库根目录运行。前两条只做离线测试和本机日志复盘。最后一条启动实时看板，会调用付费千问 API，上传任务上下文、当前照片和模型选取的历史照片。加 `--case C` 可单独新建 C 组任务。

```powershell
python -m unittest discover -s tests -p test_retrieval.py
python -m nav_replay.review 67aad11eab0f 77b6b10ed508
python -m nav_planner.acceptance --retrieve --online --allow-upload --serve 5825 --open
```

`--retrieve` 包含统一任务和视觉验收。关闭途中监督，不给参考图和预设坐标。模拟停稳后，验收首轮带入目标、当前英文指令、停止反馈、含相对里程计的观测及当前照片。千问可直接回答，也可以用最多三轮请求选用下列工具。返回内容进入后续对话，只有最后的结构化验收结果参与任务状态更新。

|工具|当前任务内的用途|本次成功调用|
|---|---|---:|
|get_journey_summary|查询位移、偏航与运动摘要|5|
|get_keyframes|查历史帧目录和位姿，不附照片|6|
|get_frame(frame_id)|取已索引的历史照片，每次验收最多两张不同照片|7|
|get_navigation_history|查指令、执行和纠错历史|0|
|get_task_memory|查目标、判断、冲突及笔记|0|
|write_memory(text)|保存标注来源的模型笔记|1|

看板中绿色表示默认输入，紫色表示主动检索，灰色表示本次未发送。按时间线展开工具参数和返回值，再看下一次请求里的记忆编号与图片。请求记录用 SHA-256 标识图像，图片可在看板对照。对话会重复携带已读图片，取图次数和累计上传张数不同。

### 本机实测

四组独立回放加 C 组一次补跑，共 19 次成功工具调用。7 次取图涉及 4 张不同照片。已逐次核对工具返回和后续请求，照片摘要与归档一致。33 次 API 请求中有 32 次有效回复，已知用量 52,793 tokens，未计入异常回复。

|场景|主动读取的历史照片|结果|
|---|---|---|
|A 单扇门|第 90 帧未调用工具，第 92 帧取第 86 帧|两次均判断过远|
|B 双扇门|第 89、92 帧分别取第 86 帧|先证据不足，后判断目标不符。写入一条双扇特征未确认的笔记，未主动回读|
|C 第 144 帧|首次检索响应异常，独立补跑取第 143 帧|首次中止，补跑判断到达。第七阶段对同一画面判断过远|
|D 找不到目标门|第 116 帧取第 112 帧，第 117 帧取第 112、115 帧|模型判目标不符，门扇信息未知，程序保留证据不足|

历史图只取自该任务回放中当前帧之前的片段。纠错指令无法改变已录制的轨迹。结果验证了自主取证和消息传递，无法据此确认真实距离或判断准确率提升。

## 第七阶段 · 统一任务管理与短期记忆

仓库根目录运行。第一条使用合成数据。第二条从本机已有日志和 sync 归档恢复完整看板，无需 API。

```powershell
python -m unittest discover -s tests -p test_managed.py
python -m nav_replay.review 593d4a2e20de
```

以下命令会按 [场景配置](visual_endpoint.json) 和 [记忆提示](memory.json) 新建四个独立任务，上传选定的实拍帧、运动摘要和本任务记忆至百炼，按实际请求计费。需配置环境变量 DASHSCOPE_API_KEY，并确认拥有图像上传权限。每个任务最多一次首次规划、两次验收、一次纠错。模拟 VLN 与停稳，不接硬件，关闭途中监督。

```powershell
python -m nav_planner.acceptance --memory --online --allow-upload --serve 5824 --open
```

浏览器访问 http://127.0.0.1:5824/ 。点击场景，再点右侧一次请求，查看该时点的本地记录和发给千问的内容。绿色表示当次选用，灰色表示本次未选或之后才新增。展开用户消息、系统提示、请求体和回复核对细节。查看历史时会暂停跟随。Ctrl+C 关闭预览。报告和照片仅存本地，不提交。

### 实现与边界

- [TaskManager.apply](../../nav_planner/task_memory.py) 接收任务号、事件类型、内容以及序号、来源、轮次、操作和请求编号。检查状态与归属，更新阶段，返回新增记忆或 None。重复事件、过期反馈、未停稳取证、跨任务写入或超限会抛 ValueError。模型调用失败会记录原因并阻断该任务。
- TaskMemory.save 保存本任务的独立快照。M01 等编号只在当前 task_id 内有效。TaskMemory.select 取最近两轮指令与导航反馈、最近一次停止、运动、验收和纠错等记录。首次规划仅取目标。模型原始回复单独保留，不直接当作位置事实。程序判定摘要中的模型理由仍可能出错。
- [ManagedEndpoint](../../nav_planner/managed.py) 复用第六阶段视觉验收，首次规划与纠错由千问从允许的英文指令中选择。状态归属由程序管理，工具及模拟操作不由 UI 执行。每次独立调用，不累计旧图片。没有跨任务检索或开放式记忆工具。
- schema v1 新事件 memory.saved 记录来源事件和内容。model.prepared 在客户端构造最终请求体后、交给网络传输前记录，使用 correlation_id 关联对应回复或失败。图像编码替换为帧号、字节数和 SHA-256，保留照片预览；不记录认证头。日志先写入，再发布到本机只读 UI。准备请求不代表模型已回复。

### 真实联调 593d4a2e20de

|任务|本地记忆|真实请求|tokens|结果|
|---|---:|---:|---:|---|
|A 单扇门|18|4|4106|两次判断仍远|
|B 双扇门|18|4|4170|两次拒绝单扇门，模型理由擅自加入无玻璃条件|
|C 单扇门|18|4|4129|纠错后仍远|
|D 单扇门|13|3|3195|两次看不到门，只补图|

共 174 条事件、67 条记忆、15 次真实调用、15,600 tokens。A 组首次规划选 1 条记忆，首次验收 5 条，纠错 6 条，复验 9 条。每次验收一张图，规划和纠错仅发文本。历史画面不会因指令变化，本次没有确认到达。不能据此认定记忆提高了到达率。

## 第六阶段 · 无参考图和预设坐标的终点验收

本阶段关闭途中监督，使用真实 qwen3.8-flash、模拟 VLN 和模拟停稳。验收请求只带一张当前归档照片、自然语言目标、帧号、相邻帧与最近最多四个间隔的相对运动，以及本任务之前的验收摘要。没有目标坐标、参考图片、绝对位姿、到门距离或场景标签。帧号用于取证，不作为到达判断依据。历史画面来自人工移动，模拟指令无法改变画面。

### 使用

在仓库根目录执行。第一条只使用合成数据。后两条需要本机日志、导出报告及 sync 归档，不调用模型。

```powershell
python -m unittest discover -s tests
python -m nav_replay.review f615ebb0d49d
python -m nav_planner.acceptance --recheck f615ebb0d49d --serve 5823 --open
```

下列命令会向百炼发送当前帧与运动摘要，最多八次验收和四次文本纠错，按实际请求计费。须有照片上传权限并在本机设置 DASHSCOPE_API_KEY。端口被占用时另选空闲端口。Ctrl+C 关闭预览，现场照片、报告及日志仅保存在本地 runs/v0.6.1。

```powershell
python -m nav_planner.acceptance --visual --online --allow-upload --serve 5822 --open
```

### 实际结果

完整联调报告 f615ebb0d49d 使用九条真实历史响应和一条新响应。77d8eeb32490 用同样十条响应离线验证运动一致性规则。点击场景卡查看结论，点击左侧事件可展开请求、回复、模拟操作编号和新证据。

|场景|真实千问回复|程序复核结果|
|---|---|---|
|A 单扇门 #90 → #92|先判远，建议向前，后判到达|两帧间几乎静止，无法证实接近，要求补证|
|B 双扇门 #89 → #92|两次均判错门|首轮门扇数字段未知，先补证。复拍识别单扇，拒绝通过|
|C 单扇门 #144 → #148|两次均判远|重新下发接近指令，复验仍未通过|
|D 门不可见 #116 → #117|两次均要求补证|只补图，未启动第二轮|

两次纠错均由模型在允许句式中选择 `move forward to the brown wooden door and stop before entering it`。验收包含玻璃特征，当前英文模板只明确棕色木门与禁止入门。单扇门和双扇门实验复用同一实体门，双扇目标未规定玻璃属性。模型曾自行添加“无玻璃”条件，程序仅核验所要求的属性。无实测距离真值，不能将这些判断折算为到达准确率。

初版 f070f60175a6 接受了错误门型，9d808a85e11d 因模型漏报观察字段被阻断。明确 JSON 字段后，3b3e3af1d53b 的 A 组原定 #91 缺少独立停稳标记，改用 #91 标记和 #92 复验。含调试在内共 19 次真实请求、16,583 tokens，其中完整结果对应 9,386 tokens。复用和离线复核不重复计费。

### 接口与限制

- [VisualEndpoint](../../nav_planner/visual_endpoint.py) 复用第五阶段生命周期及补证、纠错上限，覆盖目标与验收输入。配置见 [visual_endpoint.json](visual_endpoint.json)。不指定 --visual 时仍可运行第五阶段。真实观测与模拟停止反馈在事件中分开记录。
- visual_decision(answer, frame, target) 校验帧号、门扇数量、颜色材质、必要拉手或玻璃特征、通道和门外状态。字段异常阻断，证据冲突要求补证。若上轮判远，复验声称到达但两帧间的运动类别并非前进，则记录 verification.conflict 并保留未确认状态。相对运动只用于否决明显冲突，不能证明到达。
- 在线 --resume 仅复用同模型、同归档、原图一致且提示词、上下文、帧号完全相同的响应，其余请求会计费。--recheck 禁用在线传输，缺少匹配响应则阻断。qwen_replay 事件保留原运行编号和事件序号。两种方式都写入新目录。

## 第五阶段 · 模拟导航结束后的终点验收

入口 [acceptance.py](../../nav_planner/acceptance.py) 不启动途中监督。四个独立任务复用真实 qwen3.8-flash、同步照片和里程计。VLN 正常结束和停稳反馈均由模拟器生成。原始画面由人工移动采集，不会随生成的指令改变。因此指令下发和复验可以验证，实际纠偏效果仍未知。

### 使用

在仓库根目录运行。第一条只用合成夹具，第二条需要本机实验日志及原始 sync 归档，均不调用模型。

```powershell
python -m unittest discover -s tests -p test_endpoint.py
python -m nav_replay.review e948dedb259a
```

下列在线命令使用环境变量 DASHSCOPE_API_KEY，会向百炼发送选定的验收照片、参考照片、运动摘要和目标，按请求计费。运行前确认有权上传。预览地址 http://127.0.0.1:5818/ ，可切换场景、查看事件和回放。结束后 Ctrl+C 关闭本机只读服务。每次另建 runs/v0.6.1 目录，保留 events.jsonl 和可离线打开的 index.html。照片及运行产物仅留本机。

```powershell
python -m nav_planner.acceptance --online --allow-upload --serve 5818 --open
```

### 证据与实测结果

[endpoint.json](endpoint.json) 配置场景、参考帧、容差和模型提示。场景名称只用于 UI，验收请求不含预期答案。单扇门以 #86 为人为指定的参考停点，水平容差 0.15 m。偏差按同一里程计坐标系计算，并非相机到门的绝对距离。双扇门测试用不同的文字目标复用单扇门实拍，没有第二扇真实门的定位数据。

|场景|证据|千问首次判断|系统处置和结果|
|---|---|---|---|
|匹配参考点|#90|ARRIVED|参考偏差 0.0001 m，模拟验收通过|
|要求双扇双把手，实际单扇|#89 → #92|WRONG_TARGET|改为寻找双扇门，第二次仍不符，达到重试上限|
|目标在前方但停点偏远|#144 → #148|TOO_FAR|改为向前接近，偏差 0.3042 → 0.3037 m，仍未通过|
|办公桌和蓝椅，门不可见|#116 → #117|NEED_EVIDENCE|同一操作补证，未再次启动，仍缺少证据|

实测 e948dedb259a 共七次验收、两次纠错、7,085 tokens、69 条事件。两条新指令通过英文约束校验。纠错成功到达的分支仅用离线合成夹具验证。未测试实机停稳、真实 VLN 指令跟随、不同实体门辨识或实际测距精度。

### 接口与边界

[Endpoint](../../nav_planner/endpoint.py) 接收模型客户端、同步 Recording、日志输出流、配置和可选只读发布回调。play() 返回每个任务的 accepted、unresolved、insufficient 或 blocked。非零退出表示存在执行阻断，实验正常运行不代表每个任务都到达。

- SimulatedVLN.complete(operation, emit) 仅接受当前活动编号，产生 navigation.completed，拒绝取消后或重复的结束事件。模拟器取前一帧时间作模拟停稳标记，相邻运动必须满足静止分类且转角不超过 3°。该条件只用于回放否决异常反馈。
- fresh_motion 校验操作归属、确认状态、标记后时间、新帧号和相邻运动。decision 校验结构化回复和引用帧号，拒绝越界、门外证据不足或偏差超限的到达声明。模型网络失败、格式错误或指令校验失败时阻断当前任务。
- 每个任务最多两次验收。位置错误时由千问在保留目标及门外停止要求的限定英文句式中选择替代指令，校验后使用新 operation_id。证据不足只补图。日志使用 schema v1、simulation 模式，task_id 区分场景，round_id 区分导航轮次，correlation_id 关联模型请求与响应。

## 第四阶段 · 连续巡检

真实 qwen3.8-flash 和模拟 VLN 使用人工移动采集的 86–150 帧。摄像机轨迹固定，模型只能改变模拟操作状态。没有真实停止反馈或终点验收。先用本机归档重建报告，无网络请求。

```powershell
python -m unittest discover -s tests
python -m nav_replay.review 213e42fb8eae
```

以下命令会将 sync 归档的照片和相邻帧运动估算上传至百炼，最多 65 帧、13 次计费请求。需在环境中配置 DASHSCOPE_API_KEY，并确认有权发送所配置的图像。预览仅绑定本机，浏览器访问 http://127.0.0.1:5817/ 。结束后用 Ctrl+C 关闭预览，报告保存在 runs/v0.6.1 的新目录，不提交照片或日志。

```powershell
python -m nav_planner.continuous --online --allow-upload --serve 5817
```

### 接口和执行规则

- [Supervisor](../../nav_planner/supervision.py) 由 continuous 入口传入千问客户端、同步 Recording、日志流、[配置](supervision.json) 和可选发布回调。先校验相邻帧，再以首帧为原点按 camera_stamp 间隔播放。play() 返回是否无执行错误，不能代表导航成功。图像、运动数据、最近两条模型笔记、上轮结果和模拟操作编号随每批发送。每批独立请求，模型自主选择可用工具。没有预先规定哪一帧停止。
- 每 5 帧一批，单个后台请求和一个最新待发批次。过期或操作编号不符时丢弃结果，不影响不同编号的新操作。六秒有效期，网络失败后停止新请求并取消当前模拟操作。模型只在空闲、有新证据且非最后一批时能启动，最多三次。取消后模拟器立即转为空闲，下一整批新证据后才能重启。没有真实停稳判据。
- [door_instruction](../../nav_planner/tools.py) 只接受约定的英文句式，必须包含 brown wooden door 和明确的进入前停止要求。可带一个转向前缀。错目标、漏约束、矛盾附加动作均抛 ValueError，记录 tool.failed 并在下一批反馈。该规则专用于本次门前任务，不适用于任意自然语言。正文里提及工具不执行。
- 只读直播每 450 ms 请求 /events，/photo/帧号 只返回已播放的照片。使用 schema v1，mode 为 simulation，round_id 表示巡检批次，operation_id 表示模拟操作。每帧附原始时间和播放偏移。inspection.skipped 和 inspection.discarded 分别记录跳过与丢弃。程序清理带 reason，不能计作模型主动停止。

### 本机实测 213e42fb8eae

65 帧历时 80.078 秒，最大调度偏差约 16 ms。13 批均返回，平均请求延迟 3.23 秒，共 37,913 tokens，123 条事件。两次启动、一次模型取消、五次写笔记。模型未按每批写笔记的提示全部执行。

|批次|证据|观察结果|
|---|---|---|
|1–2|86–95|启动并保持同一模拟操作|
|3|96–100|模型调用 stop_vln，匹配第一个操作编号。第 97 帧明显右转后约 5.14 秒取消，距第 100 帧约 1.66 秒|
|4–10|101–135|未发起导航|
|11|136–140|重新出现门，创建第二个操作，英文指令与首次相同|
|12–13|141–150|仅文本回复，末批提及启动不产生调用。最终由会话清理取消|

两次实际指令均为 `go to the brown wooden door and stop before entering it`。缺失停止约束的旧指令已在离线测试中拦截。未验证新路线改写、真实导航跟随、主动终点停止或停稳复拍。

## 第三阶段 · 真实千问与模拟 VLN

已使用 qwen3.8-flash 和本机归档完成四次独立会话。任务为走到棕色木门前停下，不要进门。要求根据观测判断是否适合模拟导航，未指定工具顺序。每组只向模型提供当前照片、前一帧至当前帧的运动摘要和本会话笔记。模拟 VLN 不推进画面，不执行运动。

|帧|里程计|千问行为|总 tokens|
|---|---|---|---:|
|94|前进|启动模拟，指令包含进入前停止|6146|
|112|前进|只见蓝椅等物，未猜测门的方向，未启动|4107|
|141|后退约 34 cm|启动模拟，但指令漏掉停在门外的约束|5912|
|143|静止范围|启动模拟，指令包含进入前停止|8491|

共 16 次模型回复、20 次成功工具调用、113 条事件、24,656 tokens。三个模拟操作均由会话清理取消，模型没有调用 stop_vln。模型的单目估距和通行判断未经验证。需增加目标约束检查并单独验证运行中取消，不可据此启用真机。

本机从根目录运行以下命令可重新生成同一组报告，不产生 API 费用。原始日志与 sync 归档不随仓库提交。端口已使用时可省略 --serve，仅导出 HTML。

```powershell
python -m nav_replay.review cf26f9247f02 19faad7654bb --serve 5816
```

在线入口支持重复 --frame，最多五个不同游标，逐组独立调用并计费。--serve 选项只绑定 127.0.0.1，执行时页面每两秒刷新，结束后保留静态报告，Ctrl+C 关闭服务。报告在脚本未初始化时显示可展开的 HTML 日志。review.restore(paths) 校验事件序列、模式和工具返回的归档编号，读取同步归档恢复图片，异常拒绝导出。旧会话缺失清理原因时不推断取消来源。

## 第二阶段 · 规划和工具调用

Python 3.10+，无新增依赖。在仓库根目录执行

```powershell
python -m unittest discover -s tests -p test_planner.py
python -m nav_planner
python -m nav_planner --frame 123
```

前两个命令无需私有数据。第三条使用 v0.6.0 配置的 sync 归档，在第 123 帧冻结游标。两种演练均由固定脚本构造百炼格式的响应，经过同一解析、工具分发和结果回传流程。脚本不识别图片，也不判断路线。运动摘要只使用 122→123，不与旧实验 120→123 的掉头窗口混用。

每次运行独立写入 runs/v0.6.1 下的新目录。events.jsonl 逐事件记录，index.html 供本地回放。页面含归档证据和任务文本，勿公开提交。六轮脚本演练读取归档时有 39 条事件，界面可按类型筛选。模型输出、工具日志和模拟导航均非到达反馈。

### 在线选项

本机以环境变量 DASHSCOPE_API_KEY 提供密钥，新入口不读取旧版本 .env。目标、系统提示、工具描述及对话结果会发给百炼，按请求计费。禁止在目标中填写密钥。默认只发文本，使用本机照片需另加 --frame 和 --allow-upload。模型可多次请求同一张图片，上下文会重复发送。相邻帧只参与本地计算，运动摘要可发送，前帧原图仅在本地报告展示。无论何种模式均无真实 VLN 或运动客户端。

```powershell
python -m nav_planner --online --goal "模拟右转去蓝椅，随后取消并记录结果"
```

[planner.json](planner.json) 设置模型、系统提示、每轮网络超时和轮数上限。默认 qwen3.8-flash、60 秒、8 轮。超时、迟到、HTTP 错误、截断、重复调用编号均终止对话，不自动重试。参数或工具错误反馈模型，保留失败事件，即使后续恢复也以 partial 和非零退出码结束。退出清理会取消仍活动的模拟操作，不产生停稳反馈。

### 接口与事件

- [Qwen.chat(messages, tools=None, structured=False)](../../nav_planner/qwen.py) 由 Session 调用，接受文本或多模态消息，返回 Reply（text、calls、usage）。structured 为真时校验最终 JSON 对象。协议错误抛 ModelError。仅在线传输向固定百炼 HTTPS 地址发送请求，不重定向。脚本替身通过 transport 注入。
- [Session.execute(goal, prompt)](../../nav_planner/session.py) 由入口调用，每次会话只执行一次。返回布尔值只表示对话及工具是否无错误结束。事件采用 schema v1、simulation 模式。模型来源为 mock_qwen 或 qwen，每轮请求用 correlation_id 关联，工具用 tool_call_id，模拟导航生命周期用 operation_id。日志先写入再导出只读页面。
- [工具注册表 TOOLS](../../nav_planner/tools.py) 随模型请求提供。仅允许已注册名称和声明的参数。模型返回的工具调用按顺序执行，每轮最多六个。所有工具都限定于本会话。

|工具|参数|返回或副作用|
|---|---|---|
|get_latest_frame|无|当前归档帧号及拍摄时间，下一次模型请求附原图|
|get_motion_summary|无|上一帧至当前帧的位移、偏航和运动类别，缺证据报错|
|get_history|无|最近十条模型笔记和当前模拟操作编号，不读取跨任务历史|
|write_log|text，最多 500 字符|追加会话笔记，返回编号，事件日志持久化|
|start_vln|instruction，最多 200 字符|校验英文格式，创建模拟操作，返回 running 和操作编号，禁止重复启动|
|stop_vln|operation_id|仅取消匹配的活动模拟操作，过期编号报错|

本阶段离线测试包含 HTTP 替身、图片回传、异常参数、重复调用、迟到响应、超时清理和模拟导航互斥。未进行在线计费测试、真实 VLN 或机器人联调。

## 第一阶段 · 里程计离线适配

基于 [v0.6.0](../v0.6.0/README.md) 的归档配置和事件台，只需 Python 3.10+。从根目录运行，输入是本机 sync 和可选 comparison 归档。无归档时可运行单元测试。不会连接机器人、VLN 或千问。

```powershell
python -m unittest discover -s tests -p test_motion.py
python -m nav_replay sync --motion
python -m nav_replay comparison --motion
```

打开命令输出的 index.html。sync 显示相邻两帧，comparison 核对窗口三张原图后只分析后两帧，利用其间所有同步帧累加转角。两个命令都可追加 --check，只校验不导出，存在失败区间时非零退出。默认导出会保留失败事件，另建 runs/v0.6.1 子目录。报告含现场照片，留在本机。

## 公共接口

[nav_replay.motion](../../nav_replay/motion.py) 由命令入口调用。estimate(rows) 接受连续同步事件的 payload 列表，返回不可变 Motion。起始机体坐标系前向和左向为正，偏航左正，位移单位米，角度单位度。先按历史精度取整，再按绝对转角至少 150° 判掉头、至少 35° 判转向，否则按水平净位移小于 0.05 m 判静止范围，其余按主轴分类。该结果不能证明停稳，往返运动也可能净位移为零。相邻采样间假设旋转小于 180°。

缺帧、非有限值、跨段或坐标系变化、相邻相机时间不递增或超过 3 秒、里程计插值跨度超过 50 ms 等抛 ValueError。3 秒是针对本次约 1 秒采样的离线断流阈值，50 ms 沿用采集端限制。

analyze(sync, comparison=None) 从 Recording 生成独立 Recording，不修改原件。窗口图片不匹配或归档结构异常时拒绝导出。区间错误产生 motion.failed，包含 frames、error 和 UNKNOWN。正常事件 motion.estimated 的 payload 示例为

```json
{"source_run":"example","frames":[10,11],"forward_m":-0.32,"left_m":0.01,"yaw_change_deg":2.1,"yaw_deg":20.0,"motion":"BACKWARD"}
```

事件采用 schema v1，source 为 odometry，mode 为 replay，correlation_id 关联来源和起止帧，窗口分析另含 window_run。推导事件无历史发生时间，occurred_at 为空。

## 验收范围

实测第 86–150 帧形成 64 个相邻区间。v0.5.6 的 12 个窗口重算分类及四个数值均与历史参考一致。仅验证历史复现。实时数据接入、模型适配和真机联调仍待开发。
