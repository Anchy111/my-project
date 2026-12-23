# V0.3.2 · PC 供图与真实 VLN 单帧推理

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
