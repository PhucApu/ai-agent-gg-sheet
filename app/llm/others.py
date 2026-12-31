"""Kết nối OpenAI, Google Gemini và DeepSeek (mục 5.6). Cách gửi giống nhau, mỗi hãng chỉ khác vài tham số."""
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from .base import LLMError, Reply, ToolCall


@dataclass
class _Result:
    stop: str                       # ok, length, refused, down
    calls: list[tuple[str, str, str]]   # (id, tên công cụ, tham số dạng chữ)
    text: str
    items: list[dict]               # phản hồi gốc, gửi lại nguyên vẹn ở lần gọi sau
    input_tokens: int
    output_tokens: int


class _Vendor:
    url: str                        # ghi cứng trong code để API key của khách không bị chuyển đi nơi khác
    supported = re.compile("")      # các model dùng được cả công cụ lẫn khuôn trả lời

    def __init__(self, api_key: str, model: str):
        self.model = model
        self.http = httpx.Client(headers={"Authorization": f"Bearer {api_key}"})

    def check(self) -> None:
        """Thử key và tên model. Lệnh này không tính tiền."""
        if not self.supported.match(self.model):
            raise LLMError("LLM_MODEL_NOT_SUPPORTED")
        self.send("GET", f"/models/{quote(self.model, safe='')}")

    def send(self, method: str, path: str, body: dict | None = None, timeout: float = 15) -> dict:
        deadline, data = time.monotonic() + timeout, bytearray()
        try:
            with self.http.stream(method, self.url + path, json=body, timeout=timeout) as r:
                for part in r.iter_bytes():         # có hãng gửi dòng trống liên tục trong lúc chờ, nên phải tự canh giờ
                    data += part
                    if time.monotonic() > deadline:
                        raise LLMError("LLM_TIMEOUT")
        except httpx.TimeoutException:
            raise LLMError("LLM_TIMEOUT") from None
        except httpx.HTTPError:
            raise LLMError("LLM_UNAVAILABLE", retryable=True) from None
        if r.status_code != 200:
            raise _error(r.status_code, data.decode("utf-8", "replace").lower())
        try:
            return json.loads(data)
        except ValueError:
            raise LLMError("LLM_BAD_OUTPUT") from None


def _error(status: int, text: str) -> LLMError:
    """Đổi lỗi của hãng thành mã chung. Không giữ nguyên văn lỗi vì có thể chứa thông tin nhạy cảm."""
    if status == 429 and re.search("insufficient_quota|credit_balance_exhausted|(spend|usage)_limit_(exceeded|reached)", text):
        return LLMError("LLM_NO_CREDIT")
    if status == 400 and "api key" in text:                  # Gemini báo key sai hoặc hết hạn bằng mã 400
        return LLMError("LLM_KEY_INVALID")
    if status >= 500 or status == 408:
        return LLMError("LLM_UNAVAILABLE", retryable=True)
    code = {401: "LLM_KEY_INVALID", 402: "LLM_NO_CREDIT", 403: "LLM_KEY_INVALID", 404: "LLM_MODEL_NOT_FOUND", 429: "LLM_RATE_LIMITED"}
    return LLMError(code.get(status, "LLM_BAD_REQUEST"), retryable=status == 429)


class _Session:
    path: str

    def __init__(self, vendor: _Vendor, system: str, tools: list[dict], answer_schema: dict, history: list[dict]):
        self.v, self.system, self.tools, self.schema = vendor, system, tools, answer_schema
        self.messages: list[dict] = [{"role": m["role"], "content": m["content"]} for m in history]    # chỉ được thêm vào cuối

    def step(self, allow_tools: bool, timeout: float) -> Reply:
        limit, used_in, used_out, deadline = 4096, 0, 0, time.monotonic() + timeout
        fail = lambda code, retryable=False: LLMError(code, retryable, used_in, used_out)
        for attempt in (1, 2):
            left = deadline - time.monotonic()
            if attempt == 2 and left < 5:
                raise fail("LLM_TIMEOUT")
            try:
                data = self.v.send("POST", self.path, self.body("auto" if allow_tools else "none", limit), left)
            except LLMError as e:
                raise fail(e.code, e.retryable) from None
            try:
                r = self.read(data)
            except (KeyError, IndexError, TypeError, AttributeError):
                raise fail("LLM_BAD_OUTPUT") from None
            used_in += r.input_tokens
            used_out += r.output_tokens
            if r.stop == "refused":
                raise fail("LLM_REFUSED")
            if r.stop == "down":
                raise fail("LLM_UNAVAILABLE", True)
            if r.stop == "length":
                limit = 8192
            elif r.calls:
                if allow_tools:
                    self.messages += r.items
                    return Reply([ToolCall(i, name, self._args(name, text)) for i, name, text in r.calls], None, used_in, used_out)
            elif (answer := _answer(r.text, self.schema)) is not None:
                self.messages += r.items
                return Reply([], answer, used_in, used_out)
        raise fail("LLM_BAD_OUTPUT")

    def _args(self, name: str, text: str) -> dict:
        """Tham số hỏng thì trả về rỗng, công cụ sẽ báo lại để model gọi cho đúng."""
        try:
            args = json.loads(text)
        except (ValueError, TypeError):
            return {}
        schema = next((t["input_schema"] for t in self.tools if t["name"] == name), {})
        return _fill(args, schema) if isinstance(args, dict) else {}

    def add_feedback(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})


# --- OpenAI: Responses API, vì các model mới chỉ cho gọi công cụ qua đường này ---------

class OpenAI(_Vendor):
    url = "https://api.openai.com/v1"
    supported = re.compile(r"gpt-([5-9]|\d\d)")

    def start(self, system, tools, answer_schema, history):
        return _Responses(self, system, tools, answer_schema, history)


class _Responses(_Session):
    path = "/responses"

    def body(self, tool_choice: str, limit: int) -> dict:
        return {
            "model": self.v.model, "instructions": self.system, "input": self.messages, "tool_choice": tool_choice,
            "tools": [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["input_schema"],
                       "strict": True} for t in self.tools],
            "text": {"format": {"type": "json_schema", "name": "answer", "schema": self.schema, "strict": True}},
            "reasoning": {"effort": "low"}, "max_output_tokens": limit,
            "store": False,                 # không để hãng lưu hội thoại của khách
        }

    def read(self, data: dict) -> _Result:
        items = data["output"]
        parts = [p for i in items if i["type"] == "message" for p in i["content"]]
        reason = (data.get("incomplete_details") or {}).get("reason")
        stop = "ok"
        if any(p["type"] == "refusal" for p in parts) or reason == "content_filter":
            stop = "refused"
        elif data["status"] == "incomplete":
            stop = "length"
        elif data["status"] != "completed":
            stop = "down"
        usage = data.get("usage") or {}
        return _Result(stop, [(i["call_id"], i["name"], i["arguments"]) for i in items if i["type"] == "function_call"],
                       next((p["text"] for p in reversed(parts) if p["type"] == "output_text"), ""), items,
                       usage.get("input_tokens", 0), usage.get("output_tokens", 0))

    def add_tool_results(self, results) -> None:
        self.messages += [{"type": "function_call_output", "call_id": i, "output": text} for i, text, _ in results]


# --- Gemini và DeepSeek: Chat Completions ----------------------------------------------

class Gemini(_Vendor):
    url = "https://generativelanguage.googleapis.com/v1beta/openai"
    supported = re.compile(r"gemini-(?![12]\b)")          # đời 1 và 2 không dùng chung công cụ với khuôn trả lời được

    def start(self, system, tools, answer_schema, history):
        return _Chat(self, system, tools, answer_schema, history, [_optional(t["input_schema"]) for t in tools], {
            "reasoning_effort": "low",
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": answer_schema, "strict": True}}})


class DeepSeek(_Vendor):
    url = "https://api.deepseek.com"

    def check(self) -> None:
        if self.model not in [m["id"] for m in self.send("GET", "/models").get("data", [])]:
            raise LLMError("LLM_MODEL_NOT_FOUND")

    def start(self, system, tools, answer_schema, history):
        # DeepSeek chỉ bảo đảm trả về JSON, không bảo đảm đúng khuôn, nên khuôn phải ghi trong hướng dẫn.
        system += ("\n\nKhi đã đủ thông tin, câu trả lời cuối chỉ gồm một đối tượng JSON đúng theo JSON Schema sau, không kèm chữ nào khác:\n"
                   f"{json.dumps(answer_schema, ensure_ascii=False)}\nVí dụ: "
                   '{"language": "Tiếng Việt", "outcome": "smalltalk", "answer": "Dạ em chào anh/chị ạ.", "source_ids": []}')
        # Tắt chế độ suy luận: khi bật, hãng đòi gửi lại phần suy luận của mọi lượt trước, mà hệ thống không lưu phần đó.
        return _Chat(self, system, tools, answer_schema, history, [t["input_schema"] for t in tools], {
            "thinking": {"type": "disabled"}, "response_format": {"type": "json_object"}})


class _Chat(_Session):
    path = "/chat/completions"

    def __init__(self, vendor, system, tools, answer_schema, history, parameters: list[dict], extra: dict):
        super().__init__(vendor, system, tools, answer_schema, history)
        self.fixed = extra | {"model": vendor.model, "tools": [
            {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": p}}
            for t, p in zip(tools, parameters)]}

    def body(self, tool_choice: str, limit: int) -> dict:
        return self.fixed | {"messages": [{"role": "system", "content": self.system}, *self.messages],
                             "tool_choice": tool_choice, "max_tokens": limit}

    def read(self, data: dict) -> _Result:
        choice, usage = data["choices"][0], data.get("usage") or {}
        message = choice["message"]
        reason = choice.get("finish_reason")
        stop = {"length": "length", "content_filter": "refused", "insufficient_system_resource": "down", "aborted": "down"}.get(reason, "ok")
        if message.get("refusal"):
            stop = "refused"
        calls = [(c["id"], c["function"]["name"], c["function"]["arguments"]) for c in message.get("tool_calls") or []]
        used_in = usage.get("prompt_tokens", 0)
        # Lấy tổng trừ đi phần gửi, vì có hãng không cộng phần suy luận vào completion_tokens dù vẫn tính tiền.
        used_out = max(usage.get("completion_tokens", 0), usage.get("total_tokens", 0) - used_in)
        return _Result(stop, calls, message.get("content") or "", [message], used_in, used_out)

    def add_tool_results(self, results) -> None:
        self.messages += [{"role": "tool", "tool_call_id": i, "content": text} for i, text, _ in results]


# --- Khuôn dữ liệu ---------------------------------------------------------------------

def _nullable(schema: dict) -> bool:
    return "null" in (schema.get("type") or ()) or {"type": "null"} in schema.get("anyOf", ())


def _optional(schema: dict) -> dict:
    """Gemini chỉ hiểu một phần JSON Schema: ô được để trống thì bỏ khỏi required, thay vì ghi kiểu null."""
    out = {k: v for k, v in schema.items() if k != "additionalProperties"}
    if isinstance(out.get("type"), list):
        out["type"] = next(t for t in out["type"] if t != "null")
    if "anyOf" in out:
        choices = [_optional(s) for s in out.pop("anyOf") if s != {"type": "null"}]
        out |= choices[0] if len(choices) == 1 else {"anyOf": choices}
    if "items" in out:
        out["items"] = _optional(out["items"])
    if "properties" in out:
        out["required"] = [k for k in out["required"] if not _nullable(out["properties"][k])]
        out["properties"] = {k: _optional(s) for k, s in out["properties"].items()}
    return out


def _fill(value, schema: dict):
    """Điền null vào các ô bị bỏ qua, để công cụ luôn nhận đủ tham số."""
    if schema.get("type") == "object" and isinstance(value, dict):
        empty = {k: None for k, s in schema["properties"].items() if _nullable(s)}
        return empty | {k: _fill(v, schema["properties"].get(k, {})) for k, v in value.items()}
    if schema.get("type") == "array" and isinstance(value, list):
        return [_fill(v, schema["items"]) for v in value]
    return value


def _answer(text: str, schema: dict) -> dict | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if _fits(value, schema) else None


def _fits(value, schema: dict) -> bool:
    kind = schema["type"]
    if kind == "object":
        return isinstance(value, dict) and all(k in value and _fits(value[k], s) for k, s in schema["properties"].items())
    if kind == "array":
        return isinstance(value, list) and all(_fits(v, schema["items"]) for v in value)
    return isinstance(value, str) and value in schema.get("enum", [value])
