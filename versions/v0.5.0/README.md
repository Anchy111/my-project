# v0.5.0 · Go2 与 VLN 只读观测台

面向 Windows，使用 Python 3.10+、OpenSSH、同级 v0.3.3 的帧校验与模拟数据模块。安装依赖用 `python -m pip install -r requirements.txt`。本地入口为 http://127.0.0.1:5805/ 。本版不调用千问、运动 SDK、ROS 控制话题或底层启动脚本。

## 使用

- 双击 `start_monitor.cmd` 进入真实观测。确保 5803 隧道已开，狗端 SSH 主机密钥已核对。默认使用 SSH 别名 go2，也可在本机 device.local.json 设置 `{"ssh":"用户名@主机"}`，只在 SSH 终端输入密码。窗口打开后保持终端运行。已经有看板时会复用，狗端日志掉线后可再次启动以重新订阅。
- `python server.py` 默认仅加载本地模拟帧。`python server.py --live` 仅轮询 VLN，另一个终端可用 `python dog_logs.py 运行编号` 接入狗端日志。服务端终端打印运行编号。Ctrl+C 退出各自进程，关闭网页不会停止后台采集。
- `python server.py --replay 运行编号 --port 5806` 可在 5806 查看本地实测记录，不连接设备。使用 `--resume 运行编号` 继续实时观测同一批次。运行数据库在 runs/ 下，包含图片与本地日志，不随代码发布。不会自动清理，请留意磁盘用量。
- 左侧筛选系统与 VLN、狗端或异常，点事件中的帧号查看对应画面。右侧缩略图可暂停跟随，点“回到最新帧”恢复。轨迹在机体坐标系中展示，线条连接五个预测航点，短线表示相对朝向。画面是推理输入帧，非相机视频。超过 5 秒未接收新帧提示停更。服务端时间与本机接收时间可能存在偏差。

## 独立验证工具

只有 `send_frames.py` 会对 5803 写入推理请求。仅在独占实例且导航客户端关闭时，从另一个终端运行 `python send_frames.py 运行编号 --exclusive`。狗端需有 v0.4.0 的 go2_upload.py 和已工作的 ROS 彩色话题。脚本使用本机对应的狗端 ROS 配置和 InternNav Python 路径。首次调用要求缓存为空，复测须核对缓存是自己的旧测试帧，用 `--expected-ts 时间戳` 指定且至少间隔 60 秒。时间戳检查不能替代独占锁。

只读相机订阅通过 SSH 带回 6 张 JPEG，由 PC 串行 POST /navigate，首帧重置，后续保留历史。默认测试目标为棕色木门，英文可用 --instruction 指定。出现缓存冲突、超时、帧数不足或回读不符，记录失败并退出，不自动重发。推理验证结束不代表运动或到达。测试脚本不会从 UI 启动。外部客户端未接入事件日志时只能看到真实 GET 结果和缓存指令，无法还原其 POST 内容、耗时或所有中间帧。

## 模块与数据

- vln.py 只读 /health、/config、/frame，按时间戳去重。持续操作共用 operation_id，每次测试请求与响应共用 correlation_id，响应通过 frame_ts 对应独立观察到的图像。未收到的图像不补造。模式 live 表示真实观测环境，不表示执行运动。
- dog_agent.py 在设备上只读跟踪 ~/wxj/go2lidar_planner/logs 下最新的日期目录，读取 events.jsonl 及 system、motion、planner、router、observer 日志。每个文件初次读取末尾 100 行，启动历史单独标记。按关键字筛选，30 秒内重复行抑制，UI 对相同普通提示再合并五分钟。日志来源不含未落盘的终端输出。SSH 心跳仅代表订阅连接。ODOM_QUIET 为低速提示，不作为停稳证明。
- journal.py 使用 SQLite WAL 原子提交事件和相关图片，按运行分配 sequence，存储前过滤常见凭据。UTC 偏移随本地接收时间保存，设备原始时间保留在 device_time。敏感信息过滤不能保证完整，勿公开数据库。
- server.py 仅绑定回环地址，提供 GET /api/v1/runs、/api/v1/runs/{id}、/events?after=0&limit=100、/frames/{数字编号}（后两项接在运行路径后）。每个服务展示一个运行，events 返回 events 和 next_sequence，最多 200 条一页。非法参数 400，未知编号 404，写入方法不支持。浏览器轮询续读，不提供 SSE 或控制接口。
- 测试使用 `python -m unittest -v`，使用模拟及回环服务。真实验证记录了 6 次 POST，缓存图像和请求哈希均已核对。
