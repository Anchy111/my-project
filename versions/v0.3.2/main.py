"""V0.3.2 PC collector. Defaults to a temporary loopback simulation."""

import argparse
import math
from pathlib import Path

import requests

from navigate_planner.capture import capture, describe, records
from navigate_planner.mock_vln import mock_server
from navigate_planner.gallery import gallery


def main(argv=None):
    parser = argparse.ArgumentParser(description="推理帧只读采集，默认启动本机模拟服务")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--port", type=int, help="改为读取本机指定端口，例如 SSH 隧道 5803")
    mode.add_argument("--replay", type=Path, help="只读回放已保存的会话目录")
    parser.add_argument("--output", type=Path, default=Path("runs"))
    parser.add_argument("--polls", type=int, help="轮询次数上限，默认模拟 11 次，指定端口时持续采集")
    parser.add_argument("--interval", type=float, default=0.25, help="轮询间隔秒数，默认 0.25")
    args = parser.parse_args(argv)
    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("间隔必须为有限正数")
    if args.polls is not None and args.polls < 1:
        parser.error("轮询次数必须大于零")
    try:
        if args.replay:
            count = 0
            for row in records(args.replay):
                print(describe(row))
                count += 1
            print(f"回读并核验了 {count} 帧")
            return 0 if count else 1
        if args.port is None:
            print("V0.3.2 | 本机模拟 HTTP，仅使用合成门牌和模拟决策")
            with mock_server() as (base, _):
                folder, stats = capture(base, args.output, polls=args.polls or 11,
                                        interval=args.interval, simulated=True)
        else:
            if not 1 <= args.port <= 65535:
                parser.error("端口无效")
            print(f"只读访问 127.0.0.1:{args.port}，Ctrl+C 结束并生成预览")
            folder, stats = capture(f"http://127.0.0.1:{args.port}", args.output,
                                    polls=args.polls, interval=args.interval, simulated=False)
        print("轮询 {polls} 次 | 保存 {saved} | 重复 {duplicates} | 等待 {waiting} | 异常 {errors}".format(**stats))
        if not stats["saved"]:
            print("没有可用推理帧")
            return 1
        print("本地预览：", gallery(folder, stats).resolve())
        return 0
    except (OSError, ValueError, KeyError, TypeError, requests.RequestException) as exc:
        print("采集或回放失败：", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
