"""Data shared by the task manager and the offline replay adapter."""

from dataclasses import dataclass, field
from enum import Enum


class State(str, Enum):
    IDLE = "IDLE"
    NAVIGATING = "NAVIGATING"
    STOPPING = "STOPPING"
    VERIFYING = "VERIFYING"
    NEED_EVIDENCE = "NEED_EVIDENCE"
    COMPLETED = "COMPLETED"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    RETRY_LIMIT = "RETRY_LIMIT"
    STOP_UNCONFIRMED = "STOP_UNCONFIRMED"
    CANCELLED = "CANCELLED"


class Verdict(str, Enum):
    CORRECT = "CORRECT"
    INCORRECT = "INCORRECT"
    UNCERTAIN = "UNCERTAIN"


@dataclass(frozen=True)
class Task:
    task_id: str
    goal: str
    instruction: str
    max_retries: int = 2

    def __post_init__(self):
        for value in (self.task_id, self.goal, self.instruction):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("任务编号、原始目标和首轮指令必须为非空文本")
        if type(self.max_retries) is not int or self.max_retries < 0:
            raise ValueError("max_retries 必须为非负整数")


@dataclass(frozen=True)
class Event:
    task_id: str
    round_id: int
    event_id: str
    kind: str
    source: str
    data: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Transition:
    before: State
    after: State
    reason: str
    command: str | None = None
    ignored: bool = False
