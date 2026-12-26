"""Task-scoped evidence and goal validation for the single-door experiment."""
import re

from .memory_tools import relative
from .tools import door_instruction, instruction


def correction_evidence(rows, frame):
    start = min(rows)
    if frame <= start or frame not in rows:
        raise ValueError("纠错缺少本任务的历史照片或当前验收照片")
    return relative(rows,start,frame)


def check_correction(value, previous):
    if not isinstance(value,str) or len(value)>180:
        raise ValueError("纠错指令须为一行简短英文")
    def normalize(s):
        # Only normalize a connector immediately after the optional turn clause.
        s = instruction(s).lower().removesuffix(".")
        return re.sub(r"^((?:turn|bear) (?:slightly )?(?:left|right)(?: slightly)?),? and ",
                      r"\1, ",s)

    text = normalize(value)
    # Accept both adverb positions without changing the actual direction.
    def canonical(s):
        s = re.sub(r"^(turn|bear) slightly (left|right), ",r"\1 \2 slightly, ",s)
        return s.replace("door, and stop","door and stop")
    door_instruction(canonical(text))
    if canonical(text) == canonical(normalize(previous)):
        raise ValueError("纠错指令与原指令相同")
    return text
