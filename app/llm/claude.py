"""Kết nối Claude qua SDK chính thức của Anthropic."""
import json
import time

import anthropic

from .base import LLMError, Reply, ToolCall

DEFAULT_MODEL = "claude-opus-5-6"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Các model hỗ trợ tự chuyển sang model khác khi bộ lọc an toàn từ chối
WITH_FALLBACK = ("claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6", "claude-fable-5")


class Claude:
    def __init__(self, api_key: str, model: str | None = None):
        self.model = model or DEFAULT_MODEL
        # Ghi rõ base_url để biến môi trường trên máy không chuyển API key của khách đi nơi khác.
        self.client = anthropic.Anthropic(api_key=api_key, base_url="https://api.anthropic.com", max_retries=0)

    def check(self) -> None:
        """Thử key và tên model. Lệnh này không tính tiền."""
        m = _guard(lambda: self.client.models.retrieve(self.model, timeout=15))
        can = m.capabilities
        if m.lifecycle == "retired" or (can and not (can.effort.supported and can.structured_outputs.supported)):
            raise LLMError("LLM_MODEL_NOT_SUPPORTED")

    def start(self, system, tools, answer_schema, history):
        return _Session(self, system, tools, answer_schema, history)


class _Session:
    def __init__(self, provider: Claude, system: str, tools: list[dict], answer_schema: dict, history: list[dict]):
        self.p = provider
        self.messages: list[dict] = list(history)        # chỉ được thêm vào cuối, không sửa phần đã gửi
        self.fixed = {
            "model": provider.model,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "tools": [{**t, "strict": True} for t in tools],
            "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": answer_schema}},
        }
        if provider.model.startswith(WITH_FALLBACK):
            self.fixed |= {"betas": [FALLBACK_BETA], "fallbacks": "default"}

    def step(self, allow_tools: bool, timeout: float) -> Reply:
        max_tokens, used_in, used_out, deadline = 4096, 0, 0, time.monotonic() + timeout
        fail = lambda code, retryable=False: LLMError(code, retryable, used_in, used_out)
        for attempt in (1, 2):
            left = deadline - time.monotonic()
            if attempt == 2 and left < 5:
                raise fail("LLM_TIMEOUT")
            try:
                r = _guard(lambda: self.p.client.beta.messages.create(
                    **self.fixed, messages=self.messages, max_tokens=max_tokens, timeout=left,
                    tool_choice={"type": "auto" if allow_tools else "none"}))
            except LLMError as e:
                raise fail(e.code, e.retryable) from None
            # Khi có model dự phòng trả lời thay, lượt bị từ chối chỉ nằm trong iterations.
            for u in r.usage.iterations or [r.usage]:
                used_in += u.input_tokens + (u.cache_creation_input_tokens or 0) + (u.cache_read_input_tokens or 0)
                used_out += u.output_tokens
            if r.stop_reason == "max_tokens" and attempt == 1:
                max_tokens = 8192
            elif r.stop_reason != "schema_enforcement_failed" or attempt == 2:
                break

        if r.stop_reason == "tool_use":
            self.messages.append({"role": "assistant", "content": r.content})
            calls = [ToolCall(b.id, b.name, b.input) for b in r.content if b.type == "tool_use"]
            return Reply(calls=calls, input_tokens=used_in, output_tokens=used_out)
        if r.stop_reason == "end_turn":
            text = next((b.text for b in reversed(r.content) if b.type == "text"), None)
            if text:
                self.messages.append({"role": "assistant", "content": r.content})
                try:
                    return Reply(answer=json.loads(text), input_tokens=used_in, output_tokens=used_out)
                except ValueError:
                    pass
            raise fail("LLM_BAD_OUTPUT")
        raise fail("LLM_REFUSED" if r.stop_reason == "refusal" else "LLM_BAD_OUTPUT")

    def add_tool_results(self, results) -> None:
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": i, "content": text, "is_error": error} for i, text, error in results]})

    def add_feedback(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})


def _guard(call):
    """Đổi lỗi của SDK thành mã chung. Không giữ nguyên văn lỗi vì có thể chứa thông tin nhạy cảm."""
    try:
        return call()
    except anthropic.APITimeoutError:
        raise LLMError("LLM_TIMEOUT") from None
    except anthropic.APIConnectionError:
        raise LLMError("LLM_UNAVAILABLE", retryable=True) from None
    except anthropic.APIStatusError as e:
        code = {401: "LLM_KEY_INVALID", 402: "LLM_NO_CREDIT", 403: "LLM_KEY_INVALID", 404: "LLM_MODEL_NOT_FOUND",
                429: "LLM_RATE_LIMITED"}.get(e.status_code)
        if e.status_code == 400 and "credit balance" in str(e.message).lower():
            code = "LLM_NO_CREDIT"
        if e.status_code >= 500:
            raise LLMError("LLM_UNAVAILABLE", retryable=True) from None
        raise LLMError(code or "LLM_BAD_REQUEST", retryable=e.status_code == 429) from None
