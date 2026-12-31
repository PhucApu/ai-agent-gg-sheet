"""Khuôn chung cho mọi nhà cung cấp LLM. Phần còn lại của hệ thống không biết đang dùng hãng nào."""
from dataclasses import dataclass, field
from typing import Protocol


class LLMError(Exception):
    """input_tokens, output_tokens: số token đã bị tính tiền dù không có câu trả lời."""

    def __init__(self, code: str, retryable: bool = False, input_tokens: int = 0, output_tokens: int = 0):
        super().__init__(code)
        self.code, self.retryable = code, retryable
        self.input_tokens, self.output_tokens = input_tokens, output_tokens


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Reply:
    """Một phản hồi của LLM: hoặc gọi công cụ, hoặc trả lời theo khuôn."""
    calls: list[ToolCall] = field(default_factory=list)
    answer: dict | None = None
    input_tokens: int = 0
    output_tokens: int = 0


class Session(Protocol):
    def step(self, allow_tools: bool, timeout: float) -> Reply: ...
    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None: ...   # (id, nội dung, có lỗi)
    def add_feedback(self, text: str) -> None: ...


class Provider(Protocol):
    def check(self) -> None: ...
    def start(self, system: str, tools: list[dict], answer_schema: dict, history: list[dict]) -> Session: ...
