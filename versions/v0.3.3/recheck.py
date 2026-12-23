"""Offline replay of logged correction attempts with current checks."""
import argparse
import json
from pathlib import Path

from correct import loop
from navigate_planner.capture import records


def recheck(root):
    events = [json.loads(line) for line in (root / "journey.jsonl").read_text(encoding="utf-8").splitlines()]
    predictions = [e for e in events if e["event"] == "prediction"]
    reviews = [e for e in events if e["event"] == "review"]
    if not predictions or len(predictions) != len(reviews) or events[-1].get("status") in (None, "ERROR"):
        raise ValueError("日志不完整")
    def infer(text, previous):
        folder = (root / predictions.pop(0)["folder"]).resolve()
        if folder.parent != root.resolve():
            raise ValueError("非法会话目录")
        row, = records(folder)
        return folder, row

    def assess(folder, goal, history):
        return reviews.pop(0)["result"], {}

    def log(event, **data):
        if event in ("prediction", "conflict"):
            print(event, data)

    retries = len(predictions) - 1 + int(events[-1]["status"] == "REPEATED_INSTRUCTION")
    return loop(events[0]["goal"], events[0]["instruction"], infer, assess, retries, log)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    print(recheck(parser.parse_args().folder))
