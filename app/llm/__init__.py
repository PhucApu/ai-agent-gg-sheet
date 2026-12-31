"""Các hãng AI đang hỗ trợ. Thêm hãng mới: viết phần kết nối theo khuôn ở base.py rồi thêm một dòng vào PROVIDERS."""
from collections.abc import Callable
from dataclasses import dataclass

from .base import LLMError, Provider
from .claude import DEFAULT_MODEL, Claude
from .others import DeepSeek, Gemini, OpenAI


@dataclass(frozen=True)
class Vendor:
    name: str                   # tên hiện cho người dùng
    short: str                  # tên dùng trong lệnh set-key, set-model
    connect: Callable[[str, str], Provider]
    models: dict[str, str]      # tên ngắn -> tên đầy đủ, rẻ nhất đứng đầu
    default: str                # model khi gọi API mà không ghi model
    prefix: str                 # tên đầy đủ của mọi model đều bắt đầu bằng chữ này
    key_url: str

    @property
    def cheapest(self) -> str:
        return next(iter(self.models.values()))

    @property
    def env(self) -> str:
        return f"{self.short.upper()}_API_KEY"


PROVIDERS = {
    "anthropic": Vendor("Claude", "claude", Claude,
                        {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-6", "opus": "claude-opus-5-6"}, DEFAULT_MODEL,
                        "claude-", "https://platform.claude.com/keys/api-keys"),
    "openai": Vendor("OpenAI", "openai", OpenAI,
                     {"luna": "gpt-6-luna", "terra": "gpt-6.1-terra", "sol": "gpt-6.2-sol"}, "gpt-6-luna",
                     "gpt-", "https://platform.openai.com/api-keys"),
    "gemini": Vendor("Google Gemini", "gemini", Gemini,
                     {"flash-lite": "gemini-3.5-flash-lite", "helium": "gemini-helium", "neon": "gemini-4-neon"}, "gemini-3.5-flash-lite",
                     "gemini-", "https://aistudio.google.com/apikeys"),
    "deepseek": Vendor("DeepSeek", "deepseek", DeepSeek,
                       {"deepseek-flash": "deepseek-flash", "deepseek-pro": "deepseek-v4-pro"}, "deepseek-flash",
                       "deepseek-", "https://platform.deepseek.com/api_keys"),
}


def make(provider: str, api_key: str, model: str | None = None) -> Provider:
    vendor = PROVIDERS[provider]
    return vendor.connect(api_key, model or vendor.default)


def find_model(name: str) -> tuple[str, str] | None:
    """Đổi tên người dùng gõ thành (hãng, tên đầy đủ của model). Gõ tên hãng thì lấy model rẻ nhất của hãng đó."""
    name = name.strip().lower()
    for provider, v in PROVIDERS.items():
        if name in (provider, v.short):
            return provider, v.cheapest
        if name in v.models or name.startswith(v.prefix):
            return provider, v.models.get(name, name)
    return None
