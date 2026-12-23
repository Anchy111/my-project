"""Small local bilingual index for historical VLN phrasing examples."""

import json
import re
from pathlib import Path

LIBRARY = Path(__file__).resolve().parents[1] / "prompts" / "vln_examples.json"

# (weight, English word/phrase pattern, Chinese aliases). Prefer landmarks over turns.
TERMS = (
    (5, r"chairs?", "椅|座椅"),
    (5, r"couch(?:es)?|sofas?", "沙发"),
    (5, r"tables?|desks?", "桌|台球台"),
    (5, r"bench(?:es)?", "长椅|长凳"),
    (5, r"bedrooms?", "卧室"),
    (5, r"beds?", "床"),
    (5, r"kitchen", "厨房"),
    (5, r"bathroom", "卫生间|浴室|洗手间"),
    (5, r"living room", "客厅"),
    (5, r"dining room", "餐厅"),
    (5, r"(?:up|down)?stairs?|staircase|steps", "楼梯|上楼|下楼|台阶"),
    (5, r"windows?", "窗"),
    (5, r"carpet|rug", "地毯"),
    (5, r"archway", "拱门"),
    (4, r"hall(?:way)?|corridor", "走廊|过道"),
    (4, r"door(?:way)?s?", "门"),
    (4, r"turn (?:a)?round|return|go back", "返回|回到|转身|掉头"),
    (3, r"exit|leave|walk out|go out", "出去|走出|离开"),
    (3, r"enter|into", "进入|走进"),
    (3, r"past|pass", "经过|路过|越过"),
    (3, r"through", "穿过"),
    (3, r"in front of", "前面|前方|正前"),
    (3, r"behind", "背后|后面"),
    (3, r"between", "之间|中间"),
    (2, r"straight", "直走|直行|向前"),
    (2, r"left", "左"),
    (2, r"right", "右"),
)


def features(text):
    return {pattern: weight for weight, pattern, zh in TERMS
            if re.search(rf"\b(?:{pattern})\b", text, re.I) or re.search(zh, text)}


def select_examples(goal, limit=3):
    """Select up to three matches. A weak direction match alone may mislead."""
    query = features(goal)
    if not query:
        return []
    ranked = []
    for row in json.loads(LIBRARY.read_text(encoding="utf-8")):
        if row["success"] != 1:
            continue
        text = " ".join(row["episode_instruction"].split())
        tags = features(text)
        common = query.keys() & tags.keys()
        if not common or max(query[t] for t in common) < 3:
            continue
        score = sum(query[t] for t in common)
        if "left" in query and "right" in tags and "right" not in query:
            continue
        if "right" in query and "left" in tags and "left" not in query:
            continue
        ranked.append((-score, len(tags.keys() - common), len(text), text))
    return [item[-1] for item in sorted(ranked)[:max(0, min(limit, 3))]]
