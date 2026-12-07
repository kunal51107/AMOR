import httpx

from ..budget import Budget
from ..config import LiveProvider, Settings
from ..network import ServiceError
from .anthropic import AnthropicAdapter
from .base import PROBE, BoundProvider, KeyResolver
from .gemini import GeminiAdapter
from .grok import GrokAdapter
from .openai import OpenAIAdapter

CATALOG = {
    "gemini": ("Google Gemini", "gemini-3.5-flash-lite", "https://aistudio.google.com/app/apikey"),
    "openai": ("OpenAI", "gpt-5-mini", "https://platform.openai.com/api-keys"),
    "anthropic": ("Anthropic Claude", "claude-haiku-4-5", "https://platform.claude.com/settings/keys"),
    "grok": ("xAI Grok", "grok-4.7", "https://console.x.ai/"),
}


class BYOKRouter:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.gemini = GeminiAdapter(transport)
        self.adapters = {
            "gemini": self.gemini, "openai": OpenAIAdapter(transport),
            "anthropic": AnthropicAdapter(transport), "grok": GrokAdapter(transport),
        }

    def bind(self, provider: LiveProvider, model: str, key: KeyResolver) -> BoundProvider:
        return BoundProvider(provider, model, self.adapters[provider], key, self.settings)

    async def validate_connection(self, provider: LiveProvider, model: str | None, key: KeyResolver, budget: Budget) -> None:
        if not model:
            raise ServiceError(provider, "invalid_model")
        if provider == "gemini":
            await self.gemini.probe(key(), model, min(self.settings.request_timeout_seconds, budget.time_left()))
        else:
            reply = await self.bind(provider, model, key).generate(PROBE, {"purpose": "connection validation"}, budget)
            if not reply.connected:
                raise ServiceError(provider, "invalid_model_output")
