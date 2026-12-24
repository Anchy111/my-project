"""Run from the repository root with python -m nav_replay."""
import argparse
import json
import sqlite3
import sys

from .report import export
from .sources import CONFIG, load
from .motion import analyze


def main():
    parser = argparse.ArgumentParser(description="只读离线回放，不调用外部服务")
    parser.add_argument("name", nargs="?", default="demo")
    parser.add_argument("--check", action="store_true", help="只做数据校验")
    parser.add_argument("--motion", action="store_true", help="分析 sync 相邻帧或 comparison 窗口")
    parser.add_argument("--list", action="store_true", help="列出已配置的归档")
    args = parser.parse_args()
    if args.motion and args.name not in ("sync", "comparison"):
        parser.error("--motion 需要 sync 或 comparison")
    specs = json.loads(CONFIG.read_text(encoding="utf-8"))
    if args.list:
        print(*specs, sep="\n")
        return 0
    runs = {}
    for key in (specs if args.name == "all" else [args.name]):
        try:
            run = load(key)
            if args.motion:
                run = analyze(run) if key == "sync" else analyze(load("sync"), run)
                runs["motion"] = run
                failed = sum(e["type"] == "motion.failed" for e in run.events)
                print("motion failed:", failed)
                if args.check and failed:
                    return 1
            else:
                runs[key] = run
            print(key, len(run.events), "events,", len(run.images), "images")
        except (KeyError, OSError, TypeError, ValueError, sqlite3.Error) as exc:
            print(f"{key} · {exc}", file=sys.stderr)
            return 1
    if not args.check:
        print(export(runs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
