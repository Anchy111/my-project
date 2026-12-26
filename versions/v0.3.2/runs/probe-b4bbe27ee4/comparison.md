# 同图指令对照

![输入帧](frames/000001.jpg)

A Walk to the fire extinguisher on the right and stop.

B Move forward and veer right towards the fire extinguisher on the wall. Stop next to it.

|航点|A 前向 cm|B 前向 cm|A 右向 cm|B 右向 cm|A 右转 °|B 右转 °|
|---|---:|---:|---:|---:|---:|---:|
|1|0.00|3.17|0.00|0.11|20.11|13.35|
|2|3.31|10.21|0.84|1.39|42.15|30.19|
|3|9.10|25.88|2.43|3.91|60.60|45.00|
|4|9.68|21.05|3.81|4.77|82.58|67.21|
|5|15.04|31.78|7.02|8.17|104.22|83.23|

A 模式 2，停止概率 0.0217%。

B 模式 2，停止概率 0.0357%。

两次均以同一张图重置推理历史。B 的五个预测点均更靠前，右转幅度均较小。B 第四点比第三点靠后，末点仍接近右转直角。单帧无法验证到达效果，未执行运动。

[原始输出 A](../probe-17b33ae425/navigate.json) · [原始输出 B](navigate.json)
