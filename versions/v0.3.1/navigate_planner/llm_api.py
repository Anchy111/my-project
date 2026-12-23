"""Explicit, single-request Qwen client for text and visual verification."""

import base64
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import requests
import yaml
from dotenv import dotenv_values
from .prompts import system_prompt

ROOT = Path(__file__).resolve().parents[1]


def chat(messages, *, structured=False, tools=None):
    cfg = yaml.safe_load((ROOT / "configs/api.yaml").read_text(encoding="utf-8"))["llm"]
    env = dotenv_values(ROOT / ".env", encoding="utf-8-sig", interpolate=False)
    key = (os.getenv(cfg["api_key_env"]) or env.get(cfg["api_key_env"]) or "").strip()
    if not key:
        raise ValueError("请在 V0.2 目录的 .env 中配置新的 DASHSCOPE_API_KEY")
    base = (os.getenv("DASHSCOPE_BASE_URL") or env.get("DASHSCOPE_BASE_URL")
            or cfg["base_url"]).rstrip("/")
    url = urlsplit(base)
    if (url.scheme != "https" or not (url.hostname or "").endswith(".aliyuncs.com")
            or url.username or url.query or url.fragment):
        raise ValueError("请使用百炼控制台提供的 HTTPS 阿里云地址")
    body = {"model": cfg["model"], "messages": messages, "enable_thinking": False}
    if structured:
        body["response_format"] = {"type": "json_object"}
    if tools:
        body["tools"] = tools
    try:
        response = requests.post(
            base + "/chat/completions", json=body, timeout=cfg["timeout"],
            headers={"Authorization": "Bearer " + key}, allow_redirects=False,
        )
    except (requests.RequestException, UnicodeError):
        raise ValueError("百炼请求失败，请检查密钥格式、网络和地域") from None
    if response.status_code != 200:
        raise ValueError(f"百炼 HTTP {response.status_code}，请核对地域、授权、模型及额度")
    try:
        result = response.json()
        return result["choices"][0]["message"], result.get("usage", {})
    except (KeyError, IndexError, TypeError, ValueError):
        raise ValueError("百炼响应格式异常") from None


def image_part(request, path):
    image = path.read_bytes()
    if hashlib.sha256(image).hexdigest() != request["frame"]["sha256"]:
        raise ValueError("照片已改变，请重新准备请求")
    mime = request["frame"]["format"].lower()
    data = base64.b64encode(image).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/{mime};base64,{data}"}}


def verify_image(request, path):
    content = [
        {"type": "text", "text": json.dumps(request, ensure_ascii=False)},
        image_part(request, path),
    ]
    message, usage = chat([{"role": "system", "content": system_prompt("verifier", request["goal"])},
                           {"role": "user", "content": content}], structured=True)
    try:
        return json.loads(message["content"]), usage
    except (KeyError, TypeError, ValueError):
        raise ValueError("未收到有效的 JSON 判断") from None


if __name__ == "__main__":
    try:
        message, usage = chat([{"role": "user", "content": "请只回复：连接成功"}])
        print(message["content"], usage)
    except (ValueError, KeyError, TypeError) as exc:
        raise SystemExit(str(exc)) from None
