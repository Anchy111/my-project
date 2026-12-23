# V0.3.3 · 单帧自动纠错

在本目录执行。保持狗端客户端关闭。在线实验会将指定图片发给 VLN 和百炼，每轮重置共享推理历史，不调用运动 SDK。仅用于独占的 5803 测试服务。依赖见 requirements.txt，密钥使用本目录 .env 或环境变量 DASHSCOPE_API_KEY。

## 在线实验

先读取上次推理的时间戳，核对服务空闲且缓存属于自己的实验。首轮要求已有缓存且至少 60 秒未变化，后续只接受本轮产生的上一张帧。每次写入前复查两秒，仍无法排除并发写入。

```powershell
python -c "import requests; from probe import timestamp; s=requests.Session(); s.trust_env=False; print(timestamp(s,'http://127.0.0.1:5803'))"
python correct.py --online --new-test --expected-ts '替换为时间戳' --image '../../转移文档/demo.jpg' --goal '走到右侧的灭火器旁边停下。' --retries 1
```

千问生成英文指令，VLN 预测五点轨迹，千问结合图片、轨迹与同图历史复核。默认最多改写一次，可设 0 到 3 次。程序检查格式、重复和 stop 关键词，不能保证改写保留全部语义。重复、异常或达到上限会退出。CONSISTENT 仅表示模型认可当前预测，无法确认到达。

若改写后结论变为认可，但动作模式相同、停止概率差不超过 0.01、五对航点各自相距不超过 2 cm 且朝向差不超过 5°，转人工复核。这些是暂定的实验阈值。

## 离线复核

每次生成 runs/loop-*/journey.jsonl 和分轮原图、轨迹、HTML。日志包含改写理由、末点差值和 token 用量。使用当前规则重放已有记录，不联网、不修改原日志。

```powershell
python recheck.py runs/loop-26fae805e2
python -m unittest discover
```

示例目录仅在本机存在。首次联调两轮末点前向分别为 13.31 和 13.10 cm，右转分别为 105.67° 和 103.24°。原日志判定 CONSISTENT，加入上述规则后离线复核得到 MANUAL_REVIEW。

## 单独运行采集与单次推理

在本目录执行命令。首次安装使用 `python -m pip install -r requirements.txt`。无需千问密钥或机器狗。模型须在 GPU 服务器上启动，本机 5803 端口通过 SSH 隧道转发至服务器的 5803。

## 只读采集

```powershell
python main.py --port 5803 --polls 5
```

与 V0.3.1 一样，仅读取 health、config 和 frame，不产生推理。直接运行 `python main.py` 仍是本机模拟。服务器会保留上次推理帧，读到旧图不能证明模型正在接收新输入。

## 单张图片推理

**仅在独占的测试实例上使用。** 此命令发送图片和指令，调用一次 POST /navigate，携带 reset=true，清除先前的共享推理历史并更新缓存。不要在狗端导航或其他客户端正在使用该实例时运行。脚本会拒绝最近 60 秒内更新或两次观察间发生变化的缓存。该检查依赖时钟，无法代替服务端独占锁。

```powershell
python probe.py --new-test --image "../../转移文档/demo.jpg" --instruction "Walk down the hallway. Stop next to the fire extinguishers on the right."
```

也可使用本机其他 JPEG/PNG 路径。程序检查五点轨迹、输入图片、指令和回读的决策是否一致，打印结果目录。超时不自动重试，避免重复更改模型状态。未连接运动模块。

| 输出 | 内容 |
| --- | --- |
| navigate.json | 服务器原始推理结果，含耗时、五点轨迹和概率 |
| session.json | 输入来源、推理配置、PC 往返耗时及缓存验证结果 |
| frames/、decisions.jsonl | 输入原图与对应缓存决策 |
| index.html | 本地回放，含可展开的轨迹坐标 |

运行 `python main.py --replay "runs/实际会话目录名"` 可重新核验图片。运行 `python -m unittest discover` 只做本机测试。

## 首次联调

384×384 走廊图，traj5 模型，GPU 推理计时 160.1 ms，PC 请求往返 192.05 ms，mode=2，stop_prob 约 0.000123。后续 5 次轮询保存 1 帧并过滤 4 次重复。结果只说明单张图片推理与回读成功，不能说明导航完成或评估连续推理性能。
