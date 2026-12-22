"""PC-side assembly of phase-specific model instructions and allowed tool schemas."""

import json
import re
from pathlib import Path
from .examples import select_examples

ROOT = Path(__file__).resolve().parents[1]


def system_prompt(phase, goal=""):
    if phase not in ("planner", "verifier"):
        raise ValueError("未知任务阶段")
    parts = [(ROOT / "prompts" / f"{name}.md").read_text(encoding="utf-8").strip()
             for name in ("system", phase, "vln")]
    examples = select_examples(goal)
    if examples:
        parts.append("以下历史指令只示范英文表达，不代表当前路线或目标。\n"
                     + "\n".join("- " + text for text in examples))
    return "\n\n".join(parts)


def schema(name, ids=None):
    config = json.loads((ROOT / "configs/tools.json").read_text(encoding="utf-8"))
    fn = {"name": name, **config[name]}
    if ids is not None:
        spec = fn["parameters"]["properties"]["ids"]
        spec["items"]["enum"] = sorted(ids)
        spec["maxItems"] = min(len(ids), spec["maxItems"])
    return {"type": "function", "function": fn}


def check_instruction(value):
    """Basic format guard only. This does not validate route feasibility."""
    if not isinstance(value, str) or not value.isascii() or not value.isprintable():
        raise ValueError("VLN 指令应为单行英文文本")
    text = re.sub(r"([.,])(?=[A-Za-z])", r"\1 ", " ".join(value.split()))
    # Quoted sign labels, e.g. the letter "B", are part of some routes.
    plain = re.sub(r'"[A-Za-z0-9][A-Za-z0-9 \x27-]*"', "label", text)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 '-]*(?:[.,] [A-Za-z][A-Za-z0-9 '-]*)*\.?", plain):
        raise ValueError("请使用英文动作句，逗号或句号后用空格分隔")
    return text
