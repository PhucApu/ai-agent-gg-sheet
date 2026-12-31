from .base import LLMError, Provider
from .claude import DEFAULT_MODEL, Claude

PROVIDERS = {"anthropic": (Claude, DEFAULT_MODEL)}


def make(provider: str, api_key: str, model: str | None = None) -> Provider:
    return PROVIDERS[provider][0](api_key, model)
