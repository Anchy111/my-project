# v0.4.1 · 实拍归档与离线调试台

在此目录使用 Windows Python 3.10+。两项功能可独立运行。

## 采集
运行 `python collect.py`。需要 Pillow、OpenSSH、已确认的狗端主机密钥、v0.4.0 已部署的 go2_upload.py、已运行的彩色相机发布器。SSH 登录后订阅已有话题，每隔约两秒采一张，共 12 张，远端采集进程最长 55 秒。通过 SSH 标准输出传输，不依赖 5804。每批保存到单独的 runs/go2-*/，打开 index.html 看图。frames.jsonl 记录 Windows 接收时间、来源、尺寸和校验值。采集不调用导航、运动或云端接口。

## 回放
运行 `python replay_ui.py` 后打开 [调试台](runs/console.html)。按 [UI_DESIGN.md](https://github.com/xfeiyang403/navigate_planner/blob/70d0759e7b871c350e45df3de3e41e0055547e67/UI_DESIGN.md) 第一阶段，读取 ../v0.2/runs 下的 events.jsonl，生成只读本地快照。新日志需重新生成。没有相机面板、运动控制或写入 API。

旧回放按任务和轮次分组，已请求不代表开始执行。日志没有的耗时、进度和工具结果留空。调试台只做常见敏感字段过滤，文件仍含任务文本，请勿公开分享。运行 `python -m unittest -v` 测试适配器。
