# v0.5.1 · 千问六帧复核

独立命令行程序复用 v0.5.0 的本地事件库、帧索引和只读看板，使用 v0.3.3 的百炼客户端及工具定义。只支持已完成的六帧推理验证。它读取已经存在的请求和帧，给出新的规划建议，保留原 VLN 指令供对照。不会向 VLN 发出请求，不连接机器狗，不修改任务状态。

## 查看本次结果

启动 v0.5.0 看板，打开左侧“千问 · 规划 / 工具 / 验收”或访问 http://127.0.0.1:5805/?tab=qwen 。旧页面需要刷新。历史记录可用 v0.5.0 目录下的 `python server.py --replay 运行编号 --port 5806` 查看。此时访问 5806 端口，不调用百炼。

## 复测

在本目录使用 Python 3.10+，依赖 v0.3.3 的 requirements.txt。密钥来自 DASHSCOPE_API_KEY 环境变量或本机 v0.2/.env。仅在有权向百炼发送照片时执行，重复运行会产生新的 API 用量。运行编号取自看板顶栏，操作编号取自“6 帧推理已核验”事件详情中的 operation_id。

```powershell
python -m unittest -v
python replay.py 运行编号 --operation 操作编号 --online
```

每次完整回放调用千问五次。首次生成文字规划，随后三轮模型工具请求依次读取该操作的路程摘要和两组三张照片。工具顺序和帧号由实验协议限定，执行器校验模型返回的函数名和参数。工具回传帧号及字节数，最后一次视觉请求统一携带六张原图。原图通过时间戳、原请求与 SHA-256 校验。仅支持棕色木门实验目标。

左侧事件使用 mode=replay、独立 task_id 和 operation_id，原推理批次为 payload.original_operation。工具请求与结果共享 tool_call_id 和 correlation_id。界面只显示请求摘要、公开结构化结果、耗时与用量。使用 verifier.completed 记录视觉意见，stop_confirmed 为 false，task_success 未知。工具越界、响应损坏或证据引用异常时写入失败事件，不推断到达，也不自动重试。
