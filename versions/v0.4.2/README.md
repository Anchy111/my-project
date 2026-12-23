# v0.4.2 · Go2 多视角离线决策对照

在 Windows 本目录执行。依赖同级 v0.3.3 的 Python 模块和依赖包、百炼环境变量（兼容 v0.2/.env）、狗端已部署的 v0.4.0/go2_upload.py。实拍图、事件和回放均保存在被 Git 忽略的 runs/ 中。

1. `python capture_views.py` 只读订阅已发布的相机话题，约 90 秒后自动结束。打开采集目录的 index.html，选择同一棕色木门的不同视角。
2. 仅在独占测试端口时执行在线实验。确认狗端导航客户端关闭，核对上次测试的缓存时间戳。每张图都会重置 VLN 历史。要求已有时间戳且缓存至少 60 秒未更新，检查不能代替服务端锁。
3. 命令示例中的目录、帧号与时间戳需按现场替换。所选照片会发给百炼规划和复核各一次，并分别发给 5803 的 VLN 一次。代码不接运动 SDK。

```powershell
python -c "from experiment import *; s=requests.Session(); s.trust_env=False; print(timestamp(s,BASE))"
python experiment.py --source runs/go2-20261222-205516-8e327 --ids 1 9 14 20 22 25 28 --expected-ts '上次测试时间戳' --online --new-test
```

只读回放可直接打开 batch 目录的 index.html。亦可使用 `python report.py runs/batch-e37864f418` 从本地事件重新生成。照片接收时间与推理事件时间分别记录。俯视图展示原始预测，角度左正右负，不对应相机像素位置。复核建议仅记录，不自动重试。

本次使用 41 张中的 7 张，千问判为 CONSISTENT。第 14、20、22、25、28 帧的停止概率超过 0.5。参考客户端默认连续两次命中才触发停止，本实验不累计独立帧，无法确认停靠或避障成功。
