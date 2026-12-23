"""Offline by default. --online sends one image to Qwen, never robot commands."""

import argparse
import hashlib
import io
import json
from pathlib import Path

from PIL import Image

from .models import Verdict
from .prompts import check_instruction


def prepare(image: Path, goal: str, summary: str = "") -> dict:
    if not goal.strip():
        raise ValueError("原始目标不能为空")
    raw = image.read_bytes()
    with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG")) as photo:
        photo.load()
        metadata = {"format": photo.format, "width": photo.width, "height": photo.height}
    return {
        "goal": goal,
        "journey_summary": summary,
        "frame": {**metadata, "sha256": hashlib.sha256(raw).hexdigest()},
        "prompt": "在验收 JSON 中加入 frame_sha256，原样复制当前图的 frame.sha256。",
    }


def validate_reply(request: dict, reply: dict) -> Verdict:
    if not isinstance(reply, dict) or reply.get("frame_sha256") != request["frame"]["sha256"]:
        raise ValueError("缺少对应照片的标识或引用了其他照片")
    verdict = Verdict(reply.get("verdict"))
    observation = reply.get("observation")
    if not isinstance(observation, str) or not observation.strip():
        raise ValueError("缺少判断依据 observation")
    instruction = reply.get("next_instruction")
    if verdict == Verdict.INCORRECT:
        reply["next_instruction"] = check_instruction(instruction)
    elif instruction is not None:
        raise ValueError("当前判断不允许下发修正提示词")
    return verdict


def main():
    parser = argparse.ArgumentParser(description="终点验收，默认本地检查")
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--goal", required=True)
    parser.add_argument("--summary", default="")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--reply", type=Path, help="检查模拟模型返回的 JSON")
    group.add_argument("--online", action="store_true", help="发送照片、目标和摘要至百炼，可能产生费用")
    args = parser.parse_args()
    try:
        request = prepare(args.image, args.goal, args.summary)
        print(json.dumps(request, ensure_ascii=False, indent=2))
        if args.online:
            from .llm_api import verify_image
            reply, usage = verify_image(request, args.image)
            verdict = validate_reply(request, reply)
            print(f"模型判断：{verdict.value}，依据：{reply['observation']}")
            if verdict == Verdict.INCORRECT:
                print("建议指令：", reply["next_instruction"])
            print("用量：", usage)
        elif args.reply:
            reply = json.loads(args.reply.read_text(encoding="utf-8-sig"))
            verdict = validate_reply(request, reply)
            print(f"返回格式通过校验：{verdict.value}（未验证视觉判断）")
        else:
            print("本地输入检查通过，未调用模型。")
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
