import httpx
from anthropic import AsyncAnthropic

from .base import TokenResult
from .http import sdk_http


class AnthropicAdapter:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport

    async def complete(self, key: str, model: str, system: str, message: str, limit: int, timeout: float) -> TokenResult:
        async with AsyncAnthropic(
            api_key=key, base_url="https://api.anthropic.com", max_retries=0, timeout=timeout,
            http_client=sdk_http(timeout, self.transport),
        ) as client:
            response = await client.messages.create(
                model=model, system=system, max_tokens=limit,
                messages=[{"role": "user", "content": message}],
            )
        text = "".join(item.text for item in response.content if item.type == "text")
        if text.strip().startswith("```"):
            lines = text.strip().splitlines()
            if lines[-1].strip() == "```":
                text = "\n".join(lines[1:-1])
        usage = response.usage
        inputs = usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
        return text, inputs, usage.output_tokens
