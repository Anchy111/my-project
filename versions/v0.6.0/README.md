# v0.6.0 · 统一离线事件台

本版把历史记录接入同一只读入口。保留 v0.5 的原始文件、专用轨迹图和双栏对照页。公共代码在 [nav_replay](../../nav_replay/)，不导入旧版本的入口或第三方库。运行环境为 Python 3.10+ 和支持 JavaScript 的本地浏览器。

## 使用

在仓库根目录执行以下命令。首次克隆只需前两条。

```powershell
python -m unittest discover -s tests
python -m nav_replay demo
python -m nav_replay --list
python -m nav_replay comparison
python -m nav_replay all --check
python -m nav_replay all
```

打开输出路径的 index.html。可选运行和事件类型，拖动进度、播放、展开详情、核对图片。播放间隔固定，不表示模型耗时。页面不发起网络请求，不会启动 ROS、SSH、千问或 VLN。每次导出写入全新的 runs/v0.6.0 子目录。报告含现场原图和实验文本，仅宜本地使用，分享前需另行核对隐私。

## 本机验收基线

|别名|来源|事件|登记照片|
|---|---|---:|---:|
|demo|随代码提供的模拟停稳超时|2|0|
|console|v0.5.0 现场观测及 v0.5.1 后续复核|2345|6|
|supervision|v0.5.2 自动监督|128|41|
|async|v0.5.3 异步监督|141|41|
|telemetry|v0.5.4 静止遥测|141|0|
|sync|v0.5.5 原帧号 86–150|65|65|
|comparison|v0.5.6 双组对照|74|20|

照片数按运行分别统计，跨运行可能重复。实测归档保存在本机，未随代码提交。其他机器可在 [sources.json](sources.json) 中配置已有的仓库内归档。每项依次填写读取器名、相对路径，同步数据另填起止帧号（含两端）。日志与配套 JPEG 保持原名。all 要求所有配置存在，缺项报错退出，不回退到模拟数据。

## 接口与错误

- [sources.load(name)](../../nav_replay/sources.py) 由命令入口调用，按配置别名返回 Recording。SQLite 只读事务保留事件原模式，模拟数据标 simulation，历史文件回放标 replay。遥测的单调计时保留在 payload，未知发生时间为 null。相机使用原接收时间，拍摄时间另见 camera_stamp。
- [Recording.page(after=0, limit=200)](../../nav_replay/events.py) 按大于游标的顺序返回 events 和 next_sequence。页长 1–1000，错误游标抛出 ValueError。信封遵守 [UI 约定](../../UI_DESIGN.md#事件接口约定)。例如 comparison 的请求和回复用运行编号、窗口序号、组别组成 correlation_id，窗口序号不代表真实导航轮次。
- 对照记录的请求超时标 verifier.failed，实验结束保留 failed_requests 和 partial 状态。缺少结束记录、序号断裂、图片 SHA-256 不符或回复引用窗口外证据均拒绝导出。输入错误通过命令行非零退出码报告。局部脱敏不能替代人工隐私检查。
- [export(runs)](../../nav_replay/__main__.py) 接受别名到 Recording 的映射，返回新 HTML 路径。仅此步骤写报告。--check 跳过导出。

## 范围

本版验证历史记录读取与展示，未把旧版在线生产者迁入公共包。模型适配、实时流、运动控制及导航成功率不属于本次验收。原专用页面仍用于轨迹分析和 A/B 指标对比。
