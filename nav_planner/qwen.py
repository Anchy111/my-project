"""One non-streaming Chat Completions request. No redirects or automatic retries."""
from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import re
import time


class ModelError(Exception):
    pass


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    arguments: str

    def wire(self):
        return dict(id=self.id, type="function",
                    function=dict(name=self.name, arguments=self.arguments))


@dataclass(frozen=True)
class Reply:
    text: str
    calls: tuple[Call, ...]
    usage: dict

    def message(self):
        msg = dict(role="assistant", content=self.text)
        if self.calls:
            msg["tool_calls"] = [c.wire() for c in self.calls]
        return msg


def parse(data):
    try:
        choice = data["choices"][0]
        message = choice["message"]
        if message["role"] != "assistant":
            raise ValueError()
        text = message.get("content")
        if text is None:
            text = ""
        raw = message.get("tool_calls", [])
        if raw is None and choice["finish_reason"] == "stop":
            raw = []
        if not isinstance(text, str) or not isinstance(raw, list) or len(raw) > 6:
            raise ValueError()
        if choice["finish_reason"] != ("tool_calls" if raw else "stop"):
            raise ModelError("模型结束标记异常或回复被截断")
        if not raw and not text.strip():
            raise ModelError("模型未返回文本或函数调用")
        calls = []
        for item in raw:
            fn = item["function"]
            call = Call(item["id"], fn["name"], fn["arguments"])
            if (item["type"] != "function" or not re.fullmatch(r"[\w.-]{1,128}", call.id)
                    or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", call.name)
                    or not isinstance(call.arguments, str) or len(call.arguments) > 4096):
                raise ValueError()
            calls.append(call)
        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            raise ValueError()
        counts = {k: usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens") if k in usage}
        if any(type(v) is not int or v < 0 for v in counts.values()):
            raise ValueError()
        return Reply(text, tuple(calls), counts)
    except (KeyError, IndexError, TypeError, ValueError):
        raise ModelError("模型响应不完整或格式错误") from None


KEY_FILE = Path(__file__).resolve().parents[1] / ".env"


def api_key():
    """Environment wins. Read one literal assignment, never evaluate shell code."""
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if not key:
        try:
            lines = KEY_FILE.read_text(encoding="utf-8-sig").splitlines()
        except FileNotFoundError:
            lines = []
        except (OSError, UnicodeError):
            raise ModelError("无法读取项目根目录 .env") from None
        for line in lines:
            name, sep, value = line.partition("=")
            if sep and name.strip() == "DASHSCOPE_API_KEY":
                key = value.strip()
                if len(key) >= 2 and key[0] == key[-1] and key[0] in ("'", '"'):
                    key = key[1:-1]
                break
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ModelError("请在环境变量或项目根目录 .env 配置 DASHSCOPE_API_KEY")
    return key


def post(body, timeout):
    key = api_key()
    conn = http.client.HTTPSConnection("dashscope.aliyuncs.com", timeout=timeout)
    try:
        conn.request("POST", "/compatible-mode/v1/chat/completions",
                     json.dumps(body, ensure_ascii=False, allow_nan=False).encode(),
                     {"Content-Type": "application/json", "Authorization": "Bearer " + key})
        response = conn.getresponse()
        if response.status != 200:
            raise ModelError(f"百炼 HTTP {response.status}")
        return json.loads(response.read(2_000_000))
    finally:
        conn.close()


class Qwen:
    def __init__(self, model, timeout, transport=post):
        self.model, self.timeout, self.transport = model, timeout, transport
        self.source = "qwen" if transport is post else "mock_qwen"

    def chat(self, messages, tools=None, *, structured=False, before_send=None):
        body = dict(model=self.model, messages=messages, enable_thinking=False)
        if tools:
            body["tools"] = tools
        if structured:
            body["response_format"] = {"type": "json_object"}
        if before_send is not None:
            before_send(body)
        start = time.monotonic()
        try:
            data = self.transport(body, self.timeout)
        except TimeoutError:
            raise ModelError("千问请求超时") from None
        except (http.client.HTTPException, OSError, ValueError, RecursionError):
            raise ModelError("千问连接或响应异常") from None
        if time.monotonic() - start >= self.timeout:
            raise ModelError("丢弃迟到的千问响应")
        result = parse(data)
        if structured and not result.calls:
            try:
                if not isinstance(json.loads(result.text), dict):
                    raise ValueError()
            except (ValueError, RecursionError):
                raise ModelError("未收到 JSON 对象") from None
        return result
