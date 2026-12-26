# Navigate Planner 工程交接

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

[第十八阶段](versions/v0.6.1/NATIVE.md) 已完成原生决策预览和狗端合成回归，尚未在线传图或执行运动。后续复用 S2 和局部规划器。旧 walk 仅留作回归，不再采集点云。

Mac 接手请先读 [macOS 交接指南](HANDOFF_MAC.md)。下文的运行编号指原开发机上的本地记录。迁移时重新创建 Python 环境，按需单独移交获准使用的归档。历史阶段的状态以最新阶段说明为准。

[第十七阶段](versions/v0.6.1/README.md) 入口为 `nav_planner.walk`。现场记录 `runs/v0.6.1/ae06d2a59f78/index.html` 是只读联调，未发运动命令。用户已要求停止现场雷达检查，未改狗端雷达配置。请勿把离线短段测试计为已完成的真机行走。

[第十六阶段](versions/v0.6.1/README.md) 使用 `nav_planner.live_endpoint`。本机 `runs/v0.6.1/` 下的 `20e8c5d5d37b` 记录重新导航，`0752081f6f53` 记录一次真机右转与复验。各自的 index.html 可离线打开。后者只验收朝向，状态为 unresolved，无第二次动作。S2 收到停止请求后原规划目标不会恢复。下次真机试验需重新确认现场条件和推理实例独占。未开放直行、连续调整或自动轨迹执行。

[第十五阶段](versions/v0.6.1/README.md) 本机报告 `runs/v0.6.1/05aeb90e1b8d/index.html`。Go2 自由行走状态下完成目标 15° 的单次真机左转，实测 +12.17°。8° 实验收零后原始反馈中断，延迟补拍复核另见 `runs/v0.6.1/3b8f12e341eb/index.html`。已修复收零期间传感器回调暂停。S2 停止会暂停规划器，未恢复旧目标。勿直接关闭同时管理里程计桥的规划器启动脚本。

[第十四阶段](versions/v0.6.1/README.md) 启用 --motion-choice。运行 `python -m nav_planner.loop --review f6e8cf1d0dff` 可离线重建。A 组模拟前进后停在 awaiting_observation，不能拿原归档替代动作后的新视角。B 组重新导航并复验，仍过远。模拟位姿与真实里程计分开。运动后同步获取新实拍及真实停稳仍待接入。

[第十三阶段](versions/v0.6.1/README.md) 用 `python -m nav_planner.adjust --review 48607ac83426` 重建三组只读看板。运动接口位于 nav_planner/motion_tools.py，目前只有同步模拟执行器。千问三次均请求左转 25°，B 组误读正偏航。轨迹判断保持可选，未接入主流程。没有运动后的新照片或真实停稳反馈。

[第十二阶段](versions/v0.6.1/README.md) 本机用 `python -m nav_planner.direction --review 90cadd6072c4` 重建轨迹对照。三组指令在 B 组 #13 均预测负偏航，按狗端同版脚本均落入原地转向分支，估算右转 60°。仅左转末次响应做了额外的模型头通道复算。未验证真实运动。后续可分开比较多视角和不同措辞，暂不据此更改坐标正负号。

[第十一阶段](versions/v0.6.1/README.md) 已实测 `nav_planner.loop --free-correction`。用 `python -m nav_planner.loop --review 0986c9f901fe 513225ec1fff` 重建汇总。原始 B 组转向后用了 and，修复连接词校验后单独补跑。真实 VLN 收到 turn left，但后续八帧的第五个预测点偏航全为负。建议用相同归档帧、同一历史重置方式分别比较左转、直行、右转，并核对服务端与参考客户端的坐标约定。此次未连接机器人。

[第十阶段](versions/v0.6.1/README.md) 入口为 nav_planner.loop。在本机运行 `python -m nav_planner.loop --review fdb37c1dda25` 可离线重建两组报告。两个任务都完成一次纠错并达到重试上限，未验收到达。下一步可用真实变化的历史视角对照静止组。模拟停稳依旧不能替代真实执行与停止反馈。不要将旧 acceptance 的模拟 VLN 路径与本阶段混用。

[第九阶段](versions/v0.6.1/README.md) 已用真实 traj5 验证两轮推理。使用 `python -m nav_planner.shadow --check` 查询服务，缓存时间戳在 PowerShell 中须加引号。仅限独占测试，关闭运动客户端。下一步可用已有离门较远的片段测长序列，或先用新建采集目录验证无积压的跟随模式。不要用模型停止建议直接触发真实到达。原有 acceptance 入口仍为模拟。

[第八阶段自主检索](versions/v0.6.1/README.md) 已完成真实千问与模拟 VLN 联调。运行 `python -m nav_replay.review 67aad11eab0f 77b6b10ed508` 可从本机两份日志重建含 C 组失败和补跑的只读报告。新入口为 `nav_planner.acceptance --retrieve`。检索限当前任务，历史帧来自已采集的回放片段。下一轮可重点复测模型是否主动回读笔记及相同画面的判断稳定性。

[v0.6.1 第七阶段](versions/v0.6.1/README.md) 已完成任务管理和短期记忆联调。运行 `python -m nav_replay.review 593d4a2e20de` 从本机日志重建只读报告，不调用模型。新入口为 nav_planner.acceptance --memory，在线需显式开启。上轮模型理由不应被当作新增用户要求。尚未接入真实 VLN、硬件或跨任务检索。

[v0.6.1 第六阶段](versions/v0.6.1/README.md) 关闭途中监督，验收使用当前单图、相对运动与本任务验收摘要。运行 `python -m nav_planner.acceptance --recheck f615ebb0d49d` 可离线复核原始结果。A 组纠错后几乎静止，模型判断却从偏远变成到达。复核已拦截，四组均未确认真实到达。暂缓新增距离判定规则，优先统一任务管理和任务内记忆。

[v0.6.1 第五阶段](versions/v0.6.1/README.md) 的终点验收入口关闭了途中监督。本机用 `python -m nav_replay.review e948dedb259a` 重建四组真实千问报告。正确门组通过，错门与偏远组纠错后仍未通过，不可见组补证后仍不确定。仅模拟 VLN 与停稳反馈，不得将结果视为真实纠偏到达。

保留第五阶段参考点实验用于回归，主线不要求预先提供终点图或坐标。途中巡检保持可选，深度测距留到主系统完成后再评估。

[v0.6.1 第四阶段](versions/v0.6.1/README.md) 的真实千问连续巡检已完成。本机运行 `python -m nav_replay.review 213e42fb8eae` 重建报告。原始归档不提交。模型主动取消一次，最后一次取消由程序清理触发。尚未验收终点或控制真机。

[v0.6.1 第三阶段](versions/v0.6.1/README.md) 已完成四组真实千问与模拟 VLN 联调。本机执行 `python -m nav_replay.review cf26f9247f02 19faad7654bb` 重建报告。规划入口 `python -m nav_planner` 默认脚本替身，VLN 始终模拟。测试命令为 `python -m unittest discover -s tests`。

[v0.6.1 第一阶段](versions/v0.6.1/README.md) 已在原入口增加只读运动估算。执行 `python -m nav_replay sync --motion` 或 `python -m nav_replay comparison --motion`，无须启动 VLN。

当前入口为 [v0.6.0](versions/v0.6.0/README.md)。公共模块在 `nav_replay/`，版本配置和示例在 `versions/v0.6.0/`。保留旧版本用于回归，新增公共模块不通过修改 Python 搜索路径引用历史实现。

在根目录运行 `python -m unittest discover -s tests` 和 `python -m nav_replay demo`。具备本机实验归档时另运行 `python -m nav_replay all --check`。真实日志不随 Git 分发，缺失时按版本说明配置已有本地归档。严禁将演示结果当成真实联调数据。

## 历史记录 · 以下仅适用于 v0.2 及更早的交接

> **V0.2 更新** · 下文保留早期交接记录。模型配置、只读工具及 PC 统一入口已完成，最新说明以 [V0.2 README](versions/v0.2/README.md) 为准。运行 `python main.py --offline` 或 `python main.py --demo --online`。已通过 44 项离线测试。下一步补充现场样本与只读 VLN 观测，继续保留真机运动隔离。

更新于 2026-12-21 · 当前开发目录为 [versions/v0.2](versions/v0.2/README.md) · [架构与分图](README.md) · [开发路线](ROADMAP.md)

## 接手先看

**项目已跑通离线纠错流程，下一步是让真实多模态模型接替预设的终点判断。** 先在个人电脑上完成，不需要连接 Go2、GPU 服务器或安装 ROS 2。V0.1 保留为回归基线，所有新代码写入 V0.2。以后每版单独建目录。

用户任务示例为“沿走廊找到 302 室，停在门外，不要进入”。第一轮停在 303 门外，系统应保留原始约束，依据历史帧生成返回 302 的新提示词。第二轮停稳后重新验收。当前演示的帧号、观察、停止反馈和纠错文字全部来自 [场景文件](versions/v0.2/scenarios/wrong_door.json)，没有真实门牌识别或机器人运动。

| 能力 | 已验证 | 尚未完成 |
| --- | --- | --- |
| V0.1 离线任务 | 7 个场景，16 项测试通过 | 无外部设备执行器 |
| V0.2 开发版 | 继承回放，合计 20 项测试通过。可解码 JPEG/PNG，生成验收输入预览并校验模拟回复 | 未发送图片、调用模型或执行 Function Calling。照片检查与状态机仍是两个独立入口 |
| 底层 VLN 与 Go2 | 有转移包文档和参考源码，项目已据此设计对接方式 | 本项目未联调 GPU、ROS 2、运动 SDK 或实际硬件 |

上述测试于 Windows、Python 3.12.4、Pillow 10.3.0 环境复跑。两个版本的默认场景均为两轮后 `COMPLETED`。V0.2 读入本地 384×384 的 `demo.jpg` 成功。未在 macOS 实测。

## 迁移和启动

原工作目录为 `D:\Codex\VLN`。交接时此目录没有本地 Git 仓库，远端同步状态未知。换电脑时先确认两个版本的源码、场景、测试和文档都已复制。跳过虚拟环境、缓存、运行日志和密钥。原始 `转移文档/` 含内部连接信息，若后续联调需要，请私下另行转移，不要公开提交。

在工程根目录打开终端，选择对应系统的一组命令。两个版本的 Python 包名相同，请进入指定版本后再运行。

**macOS**，使用 Python 3.10 或以上版本。

```bash
cd versions/v0.2
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -v
python -m navigate_planner.replay
```

**Windows PowerShell**，可直接使用虚拟环境内的解释器。

```powershell
Set-Location .\versions\v0.2
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe -m navigate_planner.replay
```

**可选照片检查**。在 V0.2 目录，用当前虚拟环境的 Python 执行。把文件名换成自己电脑上的照片。无需原始转移包。

```bash
python -m navigate_planner.verify --image "photo.jpg" --goal "停在 302 室门外，不要进入" --summary "刚刚经过 301"
```

看到“本地输入检查通过，未调用模型”即为本阶段预期结果。查看 [V0.2 使用说明](versions/v0.2/README.md) 了解如何用 `--reply` 检查手填 JSON。若要复测 V0.1，在 [V0.1 目录](versions/v0.1/README.md) 运行相同的测试和回放命令，无需安装 Pillow。

## 代码从哪里读

| 文件 | 重点 |
| --- | --- |
| [models.py](versions/v0.2/navigate_planner/models.py) | 原始任务、事件、状态、判断枚举和状态变化 |
| [manager.py](versions/v0.2/navigate_planner/manager.py) | `TaskManager.handle` 处理事件，返回状态和待执行命令。命令目前只写入日志 |
| [replay.py](versions/v0.2/navigate_planner/replay.py) | 加载场景，按数组顺序注入模拟事件，核对终态和轮次 |
| [journal.py](versions/v0.2/navigate_planner/journal.py) | 每次运行生成 `runs/<运行编号>/events.jsonl`，可按帧号查询 |
| [verify.py](versions/v0.2/navigate_planner/verify.py) | `prepare` 解码照片并生成元数据，`validate_reply` 校验照片标识、结论和修正指令 |
| [测试目录](versions/v0.2/tests) | 状态迁移、迟到事件、可复现回放、图片与响应校验 |

正常顺序为 `start → navigation_end → stopped → verdict`。VLN 宣布到达后只进入等待停稳状态。明确错误可启动新轮次，默认最多纠错两次。证据不足时只允许补证，使用带新帧号的 `recheck`，仍不确定则人工确认。停止未确认时保持锁定。超时由场景显式注入 `stop_timeout`，当前没有真实计时看门狗。

日志中 `round_id` 是输入事件的轮次，`active_round` 是处理完后的轮次。第一次判错时分别为 1 和 2，属于正常情况。回放退出码 0 表示符合场景预期，可能包括预期中的故障或取消。

## V0.2 首要开发任务

1. **统一配置与服务商适配。** 先确认服务商、模型 ID、API 地址及图片和工具调用能力。拟新增 `configs/api.yaml`、`.env.example` 与模型适配器，目前尚不存在。密钥只放本机环境变量或未跟踪的 `.env`。Codex 开发工具的登录和项目运行时的模型配置分别管理。
2. **打通单图验收。** 保留默认离线入口，另设显式联网开关。先用可公开测试的图片覆盖 302、303、门牌模糊三组。记录延迟、token 和模型原始结论。不要把测试答案写进输入摘要。
3. **接通照片与任务事件。** 当前 `prepare` 只返回元数据，联网时需单独传图片。回复校验使用 `frame_sha256`，状态机使用整数数组 `frames`。建立本地帧索引，把任务、轮次、验收请求、帧号、采集时间和图片摘要关联起来，验证来源与时效后才能转换为 `verdict` 或 `recheck`。相同图片摘要不能证明拍摄时间或机器人已停稳。
4. **开放只读工具。** 先实现按帧读取和日志查询，再支持模型按需补图。默认只传用户要求、停止反馈、精简记忆和停稳后新图。拒绝旧轮次回复，模型超时、缺图、格式错误都不能自动发起运动。
5. **验收。** 原有 20 项测试继续通过。增加模拟 API 超时、无效 JSON、图片错配和迟到响应测试。用已标注真实照片单独报告误判、补证次数和成本。视觉判断接入后，VLN 和机器人仍可模拟。

## 已确定的部署边界

- **Windows 或 Mac** 运行 Agent、工具调度、图像与日志存储。PC 不参与跨设备 ROS Domain。PC 侧与 GPU、狗端均计划通过 HTTP 通信，可经 SSH 隧道访问。
- **GPU 服务器** 保留狗端直接上传决策图像的链路。参考服务提供 `GET /health`、`GET /config`、`GET /frame`、`POST /navigate` 和 `POST /reset`。最近推理缓存会漏掉决策点之间的画面，也可能早于停车时刻。
- **Go2** 负责相机、里程计、雷达、规划和运动。远程 Robot Bridge、停止确认、统一运动仲裁和 SDK 微调均待实现。人工取消和本地保护优先，故障停止不依赖上层 API。
- **后续巡检** 暂缓调整照片上传量。拟在狗端独立抽帧，通过现有服务器增加观察帧缓存，避免额外触发 VLN 推理。每 2 秒抽一帧、每 5 张巡检一次仅为初始实验参数。

## 联调前需注意

以下文件名来自本机转移包，未包含在纯源码交接包中。

- `api_example_windows.py` 的 `--skip-navigate` 仍会调用 `/reset`。参考服务 `test_server_traj5_viz.py` 共享模型历史，主动测试应使用隔离实例。
- `http_internvla_client_traj5.py` 每次请求携带客户端指令。只修改服务器提示词可能被下一帧覆盖。换轮时需同步客户端指令与模型历史，并使旧动作失效。
- 狗端客户端默认里程计为 `/LIO/odom_vehicle`，转移文档启动示例指定 `/utlidar/robot_odom`。以实际订阅和时间戳为准。检查进程存活、数据新鲜度及运动反馈，不能只读终端报错。
- `s2_router.py` 收到停止请求后仍可能收到新目标。真机联调前优先验证停止、控制权互斥和失联保护，再测试新一轮导航或 SDK 微调。

## 给下一位开发者的起始任务

> 先阅读 HANDOFF.md 和 versions/v0.2/README.md，在 V0.2 目录复跑测试，保留 V0.1。先做可替换的模型配置、单图终点验收和模拟服务测试，解决照片摘要到状态机帧号的映射。尚未指定模型服务商时保留离线模拟。当前阶段不修改真实 VLN 客户端、服务器和 Go2 运动链路。
