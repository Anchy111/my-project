"""Scripted API responses for a reproducible offline tool-loop demonstration."""
import json

from .qwen import Call


def scripted(with_archive):
    def respond(body, timeout):
        messages = body["messages"]
        turn = sum(m["role"] == "assistant" for m in messages)
        steps = [[("get_history", {})],
                 [("start_vln", dict(instruction="turn right, go to the blue chair"))],
                 [("stop_vln", {})],
                 [("write_log", dict(text="模拟导航已取消，无真实运动反馈。"))],
                 [("get_history", {})]]
        if with_archive:
            steps[0].extend([("get_latest_frame", {}), ("get_motion_summary", {})])
        calls = []
        if turn < len(steps):
            for index, (name, args) in enumerate(steps[turn]):
                if name == "stop_vln":
                    args["operation_id"] = json.loads(messages[-1]["content"])["operation_id"]
                calls.append(Call(f"demo-{turn}-{index}", name, json.dumps(args, ensure_ascii=False)).wire())
        msg = dict(role="assistant", content="")
        if calls:
            msg["tool_calls"] = calls
        else:
            msg["content"] = "脚本演示结束。只测试了工具交互，没有真实导航或到达反馈。"
        return dict(choices=[dict(message=msg, finish_reason="tool_calls" if calls else "stop")])
    return respond
