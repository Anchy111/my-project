# V0.2 · PC 端导航规划与视觉验收

## 统一入口

使用 Python 3.10 或以上版本。首次使用先运行 `python -m pip install -r requirements.txt` 并按下文配置密钥。

```powershell
Set-Location D:\Codex\VLN\versions\v0.2
python main.py
```

回车选择合成门牌演示，或输入自己的目标。确认联网后，PC 发送任务和匹配示例，请千问生成英文指令。自定义模式每轮按时间顺序输入最多三张沿途照片的路径，回车结束选择，再提供一张停稳后照片。输入 q 取消。判断不清时同一轮可补一张新照片。明确失败时使用修正指令进入下一轮，最多重试两次。

| 命令 | 行为 |
| --- | --- |
| `python main.py --offline` | 不联网，回放 V0.1 预设事件与判断 |
| `python main.py --demo --online` | 千问和合成门牌，最多两轮，自动同意本次计费调用 |
| `python main.py --goal "右转，停在蓝色椅子前"` | 交互确认联网后，逐轮提供自己的照片 |

所选原图复制到独立的 `runs/<运行编号>/` 目录。当前图、按需读取的历史图和日志会发给百炼，只选择允许上传的照片。每次验收最多请求三次，另有初始规划调用。`events.jsonl` 记录状态与工具，`journey.jsonl` 保存观察与帧号，`summary.json` 汇总指令与用量。

导航与停稳反馈为模拟。照片由脚本或操作者提供，不能证明机器人实际执行了动作或停稳时间。转向建议没有地图和里程计验证，不能直接下发给真机。

已实测百炼 qwen3.8-flash 文本、单图、工具调用和多图验收。原有回放使用预设判断，照片验收默认离线。联网命令会调用计费 API，不控制机器人。

## 提示词与工具配置

PC 将 [通用规则](prompts/system.md)、[首轮规划](prompts/planner.md) 或 [终点验收](prompts/verifier.md)、[英文指令规范](prompts/vln.md) 和相关历史示例组合为 system 消息，用户原话单独作为 user 消息。修改文件后重新运行命令即可。下面第一条仅预览，第二条将目标与匹配到的示例文本发送给千问，打印拟交给 VLN 的英文指令，不控制机器人。

```powershell
python -m navigate_planner.plan --goal "右转，走到蓝色椅子旁"
python -m navigate_planner.plan --goal "右转，走到蓝色椅子旁" --online
```

首轮使用 instruction，纠错使用 next_instruction。示例为 `Turn right and walk toward the blue chair. Stop in front of it.`。PC 接受单行多句英文，保留大小写、句号与引号内的英文标牌，规范空格。字符校验无法证明指令语义正确或路线可行。首轮规划入口独立于固定场景回放。

### 历史示例如何选取

[示例库](prompts/vln_examples.json) 从本地 progress.json 的 200 条抽样记录中选取 28 条 success 为 1 的指令，覆盖 10 个场景。原始文件按字节长度等分 40 段，每段起点从下一个完整记录开始取 5 条，首段从第一条开始。库中保留原始文本、场景、episode 编号和 SPL，运行时不依赖原文件。

[检索逻辑](navigate_planner/examples.py) 用中英关键词匹配地标、空间关系与动作，优先地标，过滤明显相反的左右方向。仅方向匹配或无匹配时省略示例。每次最多附加 3 条英文原句，不附带场景编号或评测指标。示例不能作为当前路径的证据。联网验收同样使用这些示例。

在同一批抽样记录上，原格式校验通过 42/200，改版后通过 200/200，其中历史成功记录从 24/125 增至 125/125。该比较只衡量输入兼容性。评估导航效果时应使用独立场景，避免将评测指令作为示例。

[工具描述](configs/tools.json) 定义名称、用途和参数。PC 只把允许使用的工具放入 API 请求的 tools 字段。自主取证首先可读日志，读取后才提供限定帧号的取图工具。执行方在 [reviewer.py](navigate_planner/reviewer.py) 中再次检查权限与参数。只编辑配置不会新增可执行功能。

## 自主取证与记忆对照实验

在本版本目录执行 `python -m navigate_planner.memory_eval --online`。也可追加 `--case route_ok` 仅跑一对。每对使用同一目标与相同像素的当前图。关闭历史时仅验收当前图，开启历史时模型可直接回答，或先调用 `read_journey_log`，再用 `get_frames` 选择日志引用的帧。每次验收最多三次请求，四对实验最多十六次计费请求，只上传合成门牌。

日志写入由 PC 端执行。每个案例使用独立的 `journey.jsonl` 保存初始索引和校验后的模型观察，`events.jsonl` 记录决策、工具参数、耗时和用量，`report.json` 汇总比较。该对照把导航重试预算设置为零，INCORRECT 后出现 RETRY_LIMIT 表示停止本次测量。UNCERTAIN 保持等待补证。场景生成器知道完整路线，真实巡检中采样可能漏掉门牌，缺少历史照片不能直接证明没有经过。

### 一轮实测结果

| 案例 | 无历史判断 / token | 允许查历史的判断 / token | 实际查历史 |
| --- | --- | --- | --- |
| 当前 302，目标 302 | CORRECT / 390 | CORRECT / 646 | 否 |
| 当前 303，目标 302 | INCORRECT / 464 | INCORRECT / 669 | 否 |
| 要求经过 302 后停在 303，沿途 301、302 | UNCERTAIN / 455 | CORRECT / 2427 | 是 |
| 相同要求，沿途 301、304 | UNCERTAIN / 447 | INCORRECT / 2430 | 是 |

无历史共 1,756 token，允许检索共 6,172 token，包含多轮调用的上下文开销。无历史组两次无法判断，符合证据不足时的预期。此次比较没有测试“全量上传历史照片”，也不能推算真实路线的准确率。工具说明本身会消耗 token。

早期实验出现过模型抄错长图片摘要值的问题，新取证流程只要求模型回传当前帧编号，PC 在本次同步请求内校验原图摘要。跨轮异步应用还需要任务与请求编号。另用一张真实走廊照片做了单图测试，模型识别出右侧两具灭火器，尚未验证实际定位。

## 两轮纠错实验

配置完成后在本版本目录执行 `python -m navigate_planner.qwen_demo --online`。程序在新建的 runs 子目录生成数字牌，不访问现场照片。第一轮提示模型调用只读工具 get_frames，PC 校验工具名和帧号后提供历史两帧与当前帧。模型提交判断及纠错指令，任务管理器决定是否进入下一轮，第二轮仅上传新图。完整实验最多三次请求。

输入为合成的 301、302、303 和第二轮 302。实际调用模型读取图像，导航结束、停稳和下一张照片由脚本模拟。日志 events.jsonl 记录状态、判断、帧号、指令、耗时及用量。模型缺少必填字段时停止模拟并转人工复核。该实验未验证真实环境定位、运动执行或自主选择取证时机。

## 联网测试

在本目录执行 `python -m pip install -r requirements.txt`。若没有 .env 文件，复制 .env.example 为 .env。仅在本机填写新建的 DASHSCOPE_API_KEY。默认按北京地域按量付费配置，其他地域或专属空间在 DASHSCOPE_BASE_URL 填写控制台对应的 OpenAI 兼容地址。系统环境变量优先于文件。

```powershell
python -m navigate_planner.llm_api
python -m navigate_planner.verify --online --image "现场照片.jpg" --goal "停在 302 室门外，不要进入"
```

第一条只发送测试文本。第二条将所选原始图片（可能包含元数据）、目标、摘要和照片标识上传给百炼，请使用允许上传的照片。结果仅供查看，尚未连接任务状态机。

## 从本机开始

使用 Python 3.10 或以上版本，在 PowerShell 进入本目录。图片功能需要 Pillow，尚未安装时执行 `python -m pip install -r requirements.txt`。

```powershell
Set-Location D:\Codex\VLN\versions\v0.2
python -m navigate_planner.verify --image "..\..\转移文档\demo.jpg" --goal "停在 302 室门外，不要进入"
python -m navigate_planner.replay
python -m unittest discover -v
```

示例照片来自本地转移包，只测试解码和请求准备。其他电脑可把 `--image` 换为任意本地 JPEG 或 PNG 路径。通过 `--summary` 传入简短路程记录。输出包含尺寸、图片摘要值、用户目标和验收提示词。

检查模拟响应时，把下列内容保存为本地 JSON，替换照片摘要值，用同一命令追加 `--reply 文件路径`。格式通过只能表明字段与照片引用匹配，不能证明视觉判断可靠。

```json
{
  "frame_sha256": "替换为上一步输出的 sha256",
  "verdict": "UNCERTAIN",
  "observation": "门牌反光，无法确认"
}
```

## 下一步

1. 用停稳后拍摄的真实图片建立三个标注组，覆盖正确门牌、错误门牌和不可辨认。历史摘要避免泄露预期答案。
2. 在标注组上评估多次请求的实际表现、耗时及 token。
3. 把调用结果绑定到任务、轮次和本次验收请求，验证照片来源与时间，拒绝过期结果。
4. 实际接入 VLN 后复验 CORRECT、INCORRECT 和 UNCERTAIN 的状态流转。超时或无效返回不得触发运动。
5. 以标注结果核对误判和漏判，复跑原有离线测试。真机运动保留给后续版本。
