# V0.4.0 · Go2 相机预览

Windows 双击 start_preview.cmd。在终端选 1 或 2，再按 SSH 提示在本机输入密码。浏览器自动打开 http://127.0.0.1:5804/ 。通过 Ctrl+C 结束。无需启动 VLN、运动程序或 GPU 服务器。

| 相机状态 | 选择 | 等效的 Windows 命令 |
| --- | --- | --- |
| 只开了机器狗，相机空闲 | 1 | `python preview.py --direct` |
| 狗端 realsense_publisher.py 已发布彩色画面 | 2 | `python preview.py` |

Windows 需要 Python 3、Pillow 和 OpenSSH。狗端需要 python3、Pillow，以及对应模式的 pyrealsense2 或 ROS 2 环境。缺少 Pillow 时在对应 Python 环境运行 `python -m pip install Pillow`。如果狗上已有相机进程占用 USB，请使用 2，避免重复打开设备。模式 2 按转移文档加载 ~/wxj/dog_env.sh 和 eth0 的 CycloneDDS 配置，仅读取 /camera/camera/color/image_raw。

本机实测请选 **2**。D455 已由狗端程序占用，直接打开会报 Device or resource busy。启动器优先使用 ~/xfy/InternNav/internnav-env/bin/python。关闭浏览器不会停止上传。在当前 Windows 环境也可以双击 stop_preview.cmd 关闭本目录启动的预览进程（需要 psutil），上传器将在下一次请求失败后退出。相机原有发布程序继续运行。

## 数据流

启动器通过一次 SSH 连接将 go2_upload.py 写入 unitree@192.168.1.75 的 ~/navigate_planner/v0.4.0/，再次启动会更新该文件。SSH 反向转发参数为 `-R 127.0.0.1:5804:127.0.0.1:5804`。不需要自己开第二条隧道，也无需为 Windows 开放局域网入站端口。保留 SSH 主机密钥检查，若提示密钥变更，先核对设备身份。

狗端每秒最多发一张 JPEG。接收器使用本次会话的随机上传凭证，仅在 Windows 回环地址监听。页面显示接收时间，超过约 5 秒未收到图片提示停更。点击缩略图暂停跟随，采集仍继续。接收器只在内存保留最近 12 张，手动保存的文件在浏览器下载目录。不会发给千问或 VLN。

## 排查

- 连接失败时看终端的 SSH 提示。检查 PC 到狗的网络和登录账号。若远程转发失败，检查狗端 5804 是否被占用及 SSH 转发权限。
- 页面等待上传时先看终端是否在等密码。模式 2 无帧时检查狗端相机发布程序和 ROS 环境。
- 本地运行 `python -m unittest -v` 可验证模拟上传、颜色、历史和异常输入，不连接机器狗。
