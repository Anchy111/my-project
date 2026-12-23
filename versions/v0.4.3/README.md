# v0.4.3 · 连续历史回放

在本目录使用 v0.4.2 的 Python 环境。依赖同级 v0.3.3 模块、v0.4.2 的 go2-20261222-205516-8e327 原始采集和 batch-e37864f418 对照日志。原图和本地结果不随 Git 发布。

## 本次回放

[逐帧图表](runs/history-a398feface/index.html) · [事件](runs/history-a398feface/events.jsonl) · [首次停止复核](runs/history-a398feface/audit.json)

41 张实拍图按采集顺序串行发送，未按原采集间隔等待。沿用千问生成的同一条棕色木门指令。仅首帧 reset=true，后续 40 帧均为 false。服务配置 num_history=8、num_near_frames=1。逐帧回读并核对输入图片、指令和决策，API 未披露历史采样索引。无里程计反馈、无运动控制。

参考客户端默认 stop_tau=0.5、stop_k=2。第 21 帧首次达标，第 22 帧首次触发，时间为首张原图接收后的 47.21 秒。第 23 到 41 帧作为延伸观察，不代表触发后继续执行运动。前 20 帧最高 9.81%，后 21 帧最低 51.20%。千问仅收到截至停止时的 22 条摘要和第 1、9、14、20、22 帧照片，图像支持停在门前，不能确认停稳或精确距离。单轨迹无位置真值，不能据此计算导航成功率。

## 离线验证及页面生成

```powershell
python analysis_run.py runs/history-a398feface
python report.py runs/history-a398feface
```

## 重新在线测试

仅在独占的 5803 测试实例且运动客户端关闭时使用。先确认服务器缓存属于上次实验且已空闲 60 秒。缓存变化、校验异常或网络失败会中止，不自动重试。中断后需从头开始新一轮。时间戳检查无法代替独占锁。

```powershell
python -c "from sequence import *; s=requests.Session(); s.trust_env=False; print(timestamp(s, BASE))"
python sequence.py --new-test --expected-ts '替换为已核实的时间戳'
python analysis_run.py runs/新目录 --qwen
python report.py runs/新目录
```

--qwen 可选，调用百炼复核停止，读取本机环境或 v0.2/.env，已有 audit.json 时不会重复发送。
