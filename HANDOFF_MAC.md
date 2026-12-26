# Navigate Planner · macOS 交接指南

[第二十阶段 · S2 真机执行记录](HANDOFF.md) 已收到 PLANNER 并产生位移，进度不足中止，未完成到达。

原生预览见 [v0.6.1 第十八阶段](versions/v0.6.1/NATIVE.md)。旧 walk 现场命令仅用于交接记录，不再运行。Mac 运行 Python 编排器和只读 UI，远端服务器运行 VLN，Go2 本机运行 ROS 2、相机、里程计、路由和运动驱动。Mac 无须配置 ROS Domain，也不需要本地 GPU。

**接手顺序**　先完成离线演练，再按需连接模型和设备。当前最重要的未验证项是从 VLN 轨迹到真机前进、停稳、拍照、验收和纠错的完整过程。

## 1. 在 Mac 上启动离线演练

以下命令使用 macOS 终端默认的 zsh。准备 Git 和 Python 3.12。若已克隆仓库，直接进入现有仓库根目录。不要复制 Windows 的虚拟环境。

```zsh
git clone https://github.com/Anchy111/my-project.git
cd my-project
git branch --show-current
git log -1 --oneline
python3.12 -m venv .venv
source .venv/bin/activate
python -V
python -m unittest discover -s tests -b
python -m nav_replay demo --check
python -m nav_planner
```

如果 `python3 -V` 已显示 3.12，可将创建环境时的 `python3.12` 换为 `python3`。新终端需重新进入仓库并激活环境。离线演练不需要 API Key、Go2、VLN 服务或第三方 Python 包。

| 检查 | 交接基线 |
|---|---|
| 单元测试 | 第二十阶段在 macOS 13.5 arm64、Python 3.12.14 通过 126 项测试 |
| 回放示例 | 输出 `demo 2 events, 0 images`。这份样例没有图片 |
| 模拟工具 | 可看到读取历史、启动模拟导航、取消、写日志和再次读取历史，末行输出报告路径 |

要直接在浏览器里看模拟过程，可再跑一次并用 macOS 的 `open` 打开报告。

```zsh
report="$(python -m nav_planner | tail -n 1)"
open "$report"
```

要看实时页，在一个终端运行 `python -m nav_planner --serve 5850`，另一个终端运行 `open http://127.0.0.1:5850/`。结束预览按 Ctrl+C。旧电脑上的 localhost 地址不会随 Git 迁移。

## 2. 先读哪些代码

| 文件 | 接手时关注 |
|---|---|
| [开发规范](DEVELOPMENT.md) 和 [UI 约定](UI_DESIGN.md) | 模块边界、事件编号、模拟与真实反馈的区分 |
| [任务管理](nav_planner/task_memory.py) | 任务、轮次、操作 ID、短期记忆、过期回执与行走预算 |
| [千问接口](nav_planner/qwen.py) 和 [工具选择](nav_planner/recovery.py) | 模型调用、工具参数与目标约束 |
| [VLN 客户端](nav_planner/traj5.py) | 首帧重置、历史保留、五个轨迹点、停止概率、缓存一致性 |
| [终点流程](nav_planner/live_endpoint.py) | 停稳取证、验收、一次纠错、复验和结束状态 |
| [短段导航](nav_planner/walk.py) | 限定轨迹段、取消、现场检查及行走后复核 |
| [PC 适配器](nav_planner/go2_adapter.py) 和 [狗端服务](versions/v0.6.1/go2_service.py) | SSH、心跳、遥控接管、收零与停稳。狗端服务只在 Go2 上执行 |
| [只读 UI](nav_replay/live_endpoint.html) 和 [预览服务](nav_replay/preview.py) | 展开时间线查看请求、图片引用、工具返回和运动反馈 |
| [版本说明](versions/v0.6.1/README.md) | 各阶段入口、实测结果和限制。历史 PowerShell 示例在 Mac 上使用下文替代 |

## 3. 迁移配置与数据

- 当前模型见 [planner.json](versions/v0.6.1/planner.json)，为 `qwen3.8-flash`。请在接手账号下确认可用性与费用。用新密钥，轮换曾在聊天中明文出现的凭据。不要复制旧机器的密码或把密钥写入 Git。
- 在线入口优先使用环境变量，其次读取项目根目录的 `.env`，单独一行填写 `DASHSCOPE_API_KEY=你的密钥`，不提交此文件。以下方式临时配置环境变量 `DASHSCOPE_API_KEY`。下列 zsh 命令隐藏输入，密钥仅保留在当前终端环境。用完执行 `unset DASHSCOPE_API_KEY`。

```zsh
read -rs 'DASHSCOPE_API_KEY?百炼 API Key: '
echo
export DASHSCOPE_API_KEY
```

- 第十八阶段使用系统 OpenSSH。S2 和旧版真机 SSH 需要 Paramiko。设备文件只写 SSH 登录名和地址，替换示例值后再用。首次连接先从设备管理员处核实主机指纹，Mac 的 `~/.ssh/known_hosts` 必须包含该主机。适配器在运行时提示输入密码，当前使用默认 SSH 端口，不读取 SSH 别名或代理密钥。

```zsh
python -m pip install -r versions/v0.6.1/requirements.txt
mkdir -p "$HOME/.config/navigate-planner"
device="$HOME/.config/navigate-planner/go2.local.json"
if [[ ! -e "$device" ]]; then
  printf '%s\n' '{"ssh":"USER@GO2_HOST"}' > "$device"
fi
chmod 600 "$device"
open -e "$device"
```

- 运行记录位于 `runs/v0.6.1/<运行号>/`。查看旧报告只需获授权的自包含 `index.html`，它可能内嵌现场照片。需要逐帧复查时再移交同目录的 `events.jsonl` 和 JPEG。历史回放还依赖 [sources.json](versions/v0.6.0/sources.json) 指定的数据库与图片，保持相对路径。新克隆执行 `nav_replay all --check` 会因本地归档缺失而失败，先用 `demo --check`。
- 单独向原维护者获取网络接入方式、服务器账号、Go2 登录信息及已部署的狗端环境。核对狗端的 `~/wxj/dog_env.sh` 和 `~/wxj/go2lidar_planner/cyclonedds_eth0.xml`。本仓库本身不能重建整套硬件环境或 VLN 权重。

## 4. 分层验证在线链路

仅检查 VLN 时，在单独的终端建立 SSH 隧道并保持开启。替换大写占位符，服务端与本机端口均为 5803。

```zsh
ssh -N -o ExitOnForwardFailure=yes -p PORT -L 127.0.0.1:5803:localhost:5803 USER@VLN_HOST
```

在激活虚拟环境的终端执行以下只读检查。确认模型已加载、策略为 traj5。连接不通先检查 VPN、SSH 登录和端口占用。

```zsh
curl -fsS http://127.0.0.1:5803/health
python -m nav_planner.walk --help
```

**仅在获准上传现场照片、允许计费、确认独占 VLN 且现场允许采集雷达后**再执行下面的现场只读命令。该入口会读取 Go2 传感器并重置 VLN 历史，不会开放底盘运动。交接时现场已要求停止雷达检查，请勿自动运行。

```zsh
ts="$(python -c 'from nav_planner.traj5 import exchange, stamp; t=stamp(exchange("/frame")); print("empty" if t is None else repr(t))')"
python -m nav_planner.walk --online --exclusive --allow-upload \
  --device "$device" --expected-ts "$ts" --port 5848
```

浏览器打开 `http://127.0.0.1:5848/`。时间戳仅用于防止覆盖并发会话。若缓存发生变化，先核实是否有其他客户端。运动权限与只读测试分开，本文不默认启用行走。

## 5. 第十七阶段历史现场结果与当时计划

| 本地运行号 | 已确认的事实 |
|---|---|
| `20e8c5d5d37b` | 千问选择重导航，真实 VLN 重新推理后未连续建议停止，未行走 |
| `0752081f6f53` | 千问选择右转 15°，收零时右转 10.71°，停稳实测 7.80°。复验认为门仍偏右，未补转 |
| `ae06d2a59f78` | 真实 VLN、千问和 Go2 只读联调，近区检查报告障碍，未下发行走 |

优先在 Mac 上复跑第 1 节，记录系统版本、芯片、Python 版本和测试结果。随后在具备通行条件、允许传感器采集且有人持遥控器接管的场地验证首个短段。分开记录预测目标、实际位移、收零、停稳、最新照片和模型结论。操作取消或证据缺失时不得宣称到达。每段目标最多 0.30 米，每个任务累计目标最多 0.60 米，最多一次纠错。这些数值是软件预算，实际停距仍需验证。
