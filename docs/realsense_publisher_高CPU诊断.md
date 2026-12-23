# realsense_publisher.py 高 CPU 诊断报告

> 日期：2026-12-23
> 对象：`~/xfy/InternNav/InternNav-deploy/onboard/realsense_publisher.py`（软链接自 `~/wxj/go2_motion/realsense_publisher.py`）
> 状态：**只读排查，未修改任何文件**

---

## 一、结论一句话

**67–74% 的 CPU 全部来自主线程的纯用户态空转，不是正常的相机采集开销。** 一个 30Hz 定时器驱动的相机发布器，理论上不该吃这么多 CPU。

## 二、实测证据链

| # | 证据 | 数据 | 说明 |
|---|---|---|---|
| 1 | 主线程独占 | 26 线程中仅主线程 `Rl`（Running）65.7%，其余 25 个全 0% | 排除多线程失控 |
| 2 | 纯用户态空转 | 1 秒内 user 态 +59 ticks（≈59% CPU），内核态仅 +2 ticks | 几乎不做 syscall |
| 3 | 不在内核等待 | `wchan = 0` | 主线程在跑用户态代码，忙等 |
| 4 | 与代码设计矛盾 | 代码用 `create_timer(1/fps)` + `rclpy.spin(node)` | 理论是 30Hz 事件驱动，不该空转 |
| 5 | 排除日志开销 | `DEPLOY_LOG_DIR` 环境变量未设置 | `dlog()` 为空操作 |

补充环境信息：

- 进程启动命令：`/home/unitree/xfy/InternNav/internnav-env/bin/python realsense_publisher.py`（无参数，默认 640×480@30fps + depth on + color on）
- 解释器：`/usr/bin/python3.8`（internnav-env 环境）
- numpy 版本：1.24.4
- 仅 1 个实例在跑
- 机器 4 核

## 三、根因分析（按可能性排序）

### ① 最可能：`wait_for_frames(timeout_ms=1000)` 与 30Hz timer 错配

```python
frames = self.pipeline.wait_for_frames(timeout_ms=1000)
```

这一行在 **30Hz 的 timer 回调里**同步阻塞等帧。RealSense 硬件 30fps 出帧，`wait_for_frames(1000ms)` 拿到帧后立即返回，随后 `align.process()` + numpy 转换 + 4 个话题发布。当整套流程耗时与 30Hz timer 周期形成竞态时，rclpy executor 会在回调返回后**立刻再次调度 timer**，形成紧耦合的高频循环，而非按 30Hz 均匀节流。

### ② 次要：深度 + RGB 双重对齐，30Hz 全量 numpy

`align.process(frames)` 每帧把 640×480 深度对齐到彩色，再各自 `np.asanyarray` + `tobytes()`。30fps 下负载不低，但通常只 10–20%，不足以单独解释 67%。

### ③ 环境差异：internnav-env 的 Python 3.8

该进程由 `internnav-env/bin/python`（实际 `/usr/bin/python3.8`）运行，非系统默认 python。此环境里的 pyrealsense2 / rclpy 版本组合可能存在已知空转 bug。

## 四、代码中值得注意的点（仅陈述，未改动）

1. **`wait_for_frames(timeout_ms=1000)`**：与 30Hz timer 周期（33ms）严重不匹配，是主要嫌疑。
2. **`create_timer(1.0 / self.fps)`**：定时器驱动主循环，但回调内做阻塞 IO（`wait_for_frames`），阻塞 IO + 定时器的组合易导致 executor 重调度。
3. **每帧发布 4 个话题**：RGB 图、深度图、RGB CameraInfo、深度 CameraInfo；其中 CameraInfo 每帧都重新构造（内参不变，可只发一次）。
4. **深度流开启但下游是否消费待确认**：scanplanner 的 `depth:=/camera/aligned_depth_to_color/image_raw` 已订阅深度，故 depth 暂不能关。

## 五、建议的验证顺序（需授权后才执行）

以下均为**可回退、低风险**的改动，需用户明确同意后才动手：

1. **观测回调真实频率**：在 `timer_callback` 入口临时打印时间差，确认是被 30Hz 节流还是空转到几百 Hz（一锤定音）。
2. **降帧率测试**：`fps` 从 30 降到 10 或 15，观察 CPU 是否成比例下降，以区分「帧处理负载」与「空转」。
3. **缩短 `wait_for_frames` 超时**：从 1000ms 降到 100ms，打断潜在的忙等。

## 六、优先级判断

| 项目 | 优先级 | 说明 |
|---|---|---|
| realsense_publisher.py（67%） | 最高 | 单个进程即可省约 50%+ CPU |
| ros2_bridge_domains.py（29%） | 高 | `spin_once(0.05)` 轮询空转 |
| s2_router.py（25%） | 中 | `select_odom` 对 400 元素 deque 全量扫描 |
| observe()（23%） | 中 | `spin_once(0.05)` + select 轮询 |
| unitree_driver.py（39%） | 中 | `recvfrom` + `sleep(0.04)` 循环 |
| scan_planner_node（75%） | 低 | 算法固有计算量，不建议动 |
