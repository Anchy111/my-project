"""Preview the actual planning prompt or explicitly request a Qwen instruction."""

import argparse
import json

from .prompts import check_instruction, system_prompt


def messages(goal):
    if not goal.strip():
        raise ValueError("目标不能为空")
    return [{"role": "system", "content": system_prompt("planner", goal)},
            {"role": "user", "content": goal}]


def plan(goal, ask):
    answer, usage = ask(messages(goal), structured=True)
    result = json.loads(answer["content"])
    if not isinstance(result, dict):
        raise ValueError("模型返回格式错误")
    if result.get("instruction") is None:
        raise ValueError(result.get("question") or "缺少导航指令")
    return check_instruction(result["instruction"]), usage


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成 VLN 指令，不下发到机器人")
    parser.add_argument("--goal", required=True)
    parser.add_argument("--online", action="store_true", help="调用百炼，默认只预览提示词")
    args = parser.parse_args()
    try:
        if args.online:
            from .llm_api import chat
            instruction, usage = plan(args.goal, chat)
            print(instruction)
        else:
            for msg in messages(args.goal):
                print(msg["role"], msg["content"], sep="\n")
    except (ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
