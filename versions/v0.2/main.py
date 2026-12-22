"""PC entry point. No robot or VLN server connection."""

import argparse
from pathlib import Path

from navigate_planner import replay
from navigate_planner.agent import DEMO_GOAL, run_session
from navigate_planner.models import State


def main(argv=None):
    parser = argparse.ArgumentParser(description="V0.2 导航助手 · PC 模拟，不控制机器人")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="离线回放预设事件，不调用 API")
    mode.add_argument("--demo", action="store_true", help="千问 + 合成门牌的两轮演示")
    mode.add_argument("--goal", help="自定义任务，随后按提示提供照片")
    parser.add_argument("--online", action="store_true", help="同意将任务、示例及选用的图片发给百炼，可能计费")
    parser.add_argument("--output", type=Path, default=Path("runs"))
    args = parser.parse_args(argv)
    if args.offline and args.online:
        parser.error("--offline 与 --online 不能同时使用")
    print("V0.2 | PC 模拟导航，未连接 Go2。")
    try:
        if args.offline:
            return replay.main(["--output", str(args.output)])
        goal = args.goal
        if not args.demo and goal is None:
            goal = input("请输入导航任务（回车演示合成门牌，输入 q 退出）：").strip()
            if goal.lower() == "q":
                return 0
            args.demo = not goal
        if args.demo:
            goal = DEMO_GOAL
        if not goal.strip():
            parser.error("任务不能为空")
        print("任务：", goal)
        if not args.online:
            consent = input("将向百炼发送任务、匹配示例和所选照片，可能计费。继续？[y/N] ")
            if consent.strip().lower() not in ("y", "yes"):
                print("已退出，未联网。离线演示可运行 python main.py --offline")
                return 0
        state = run_session(goal, args.output, demo=args.demo)
        return 0 if state == State.COMPLETED else 1
    except (EOFError, KeyboardInterrupt):
        print("\n已退出。")
        return 130
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print("任务未启动或已停止：", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
