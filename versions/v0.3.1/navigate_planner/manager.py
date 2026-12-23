"""Single-task state machine. Commands are descriptions, never hardware calls."""

from .models import Event, State, Task, Transition, Verdict


class TaskManager:
    def __init__(self, task: Task):
        self.task = task
        self.state = State.IDLE
        self.instructions: list[str] = []
        self._seen: set[str] = set()
        self._cancelling = False
        self._first_frames: set[int] = set()

    @property
    def round_id(self) -> int:
        return len(self.instructions)

    def _move(self, state: State, reason: str, command: str | None = None):
        change = Transition(self.state, state, reason, command)
        self.state = state
        return change

    def _ignore(self, reason: str):
        return Transition(self.state, self.state, reason, ignored=True)

    def _start_round(self, instruction: str, reason: str):
        self.instructions.append(instruction)
        self._first_frames.clear()
        return self._move(State.NAVIGATING, reason, "start_navigation")

    def handle(self, event: Event) -> Transition:
        if event.task_id != self.task.task_id:
            return self._ignore("其他任务")
        if event.round_id != self.round_id:
            return self._ignore("轮次不匹配")
        if event.event_id in self._seen:
            return self._ignore("重复事件")
        self._seen.add(event.event_id)

        if self.state == State.IDLE and event.kind == "start":
            return self._start_round(self.task.instruction, "开始首轮导航")
        if event.kind == "cancel":
            if self.state in (State.NAVIGATING, State.STOPPING):
                if self._cancelling:
                    return self._ignore("已在取消任务")
                self._cancelling = True
                command = "request_stop" if self.state == State.NAVIGATING else None
                return self._move(State.STOPPING, "人工取消，等待停稳反馈", command)
            if self.state in (State.VERIFYING, State.NEED_EVIDENCE):
                return self._move(State.CANCELLED, "已停稳，人工取消")
        if self.state == State.NAVIGATING and event.kind == "navigation_end":
            return self._move(State.STOPPING, "导航结束，等待停稳反馈", "request_stop")
        if self.state == State.STOPPING:
            if event.kind == "stop_timeout":
                return self._move(State.STOP_UNCONFIRMED, "未确认停稳，禁止继续")
            if event.kind == "stopped":
                if self._cancelling:
                    return self._move(State.CANCELLED, "已确认停稳，取消完成")
                return self._move(State.VERIFYING, "已确认停稳，验收终点", "verify")
        if self.state == State.VERIFYING and event.kind == "verdict":
            return self._verify(event.data, followup=False)
        if self.state == State.NEED_EVIDENCE and event.kind == "recheck":
            return self._verify(event.data, followup=True)
        return self._ignore("当前状态不接收此事件")

    def _verify(self, data: dict, followup: bool) -> Transition:
        if data.get("error") == "invalid_response":
            return self._move(State.MANUAL_REVIEW, "模型请求或验收结果校验失败")
        frames = data.get("frames")
        if (not isinstance(frames, list) or not frames
                or any(type(n) is not int or n < 0 for n in frames)):
            return self._move(State.MANUAL_REVIEW, "缺少有效的证据帧编号")
        if followup and not set(frames).difference(self._first_frames):
            return self._move(State.MANUAL_REVIEW, "补证未提供新画面")

        result = data.get("verdict")
        if result == Verdict.CORRECT:
            return self._move(State.COMPLETED, "终点符合要求")
        if result == Verdict.UNCERTAIN:
            if followup:
                return self._move(State.MANUAL_REVIEW, "补证后仍无法确认")
            self._first_frames.update(frames)
            return self._move(State.NEED_EVIDENCE, "证据不足，保持停止并补拍", "capture")
        if result == Verdict.INCORRECT:
            if self.round_id - 1 >= self.task.max_retries:
                return self._move(State.RETRY_LIMIT, "已用完纠错次数")
            instruction = data.get("next_instruction")
            if isinstance(instruction, str) and instruction.strip():
                return self._start_round(instruction.strip(), "地点错误，按修正提示词重试")
            return self._move(State.MANUAL_REVIEW, "缺少有效的修正提示词")
        return self._move(State.MANUAL_REVIEW, "无法识别验收结果")
