import httpx
from openai import AsyncOpenAI

from .base import TokenResult
from .http import sdk_http


class OpenAIAdapter:
    base_url = "https://api.openai.com/v1"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport

    def options(self, model: str) -> dict:
        return {"reasoning": {"effort": "minimal"}} if model.startswith(("gpt-5-mini", "gpt-5-nano")) else {}

    async def complete(self, key: str, model: str, system: str, message: str, limit: int, timeout: float) -> TokenResult:
        async with AsyncOpenAI(
            api_key=key, base_url=self.base_url, max_retries=0, timeout=timeout,
            http_client=sdk_http(timeout, self.transport),
        ) as client:
            answer = await client.responses.create(
                model=model, instructions=system, input=message, max_output_tokens=limit,
                store=False, text={"format": {"type": "json_object"}}, **self.options(model),
            )
        usage = answer.usage
        return answer.output_text or "", usage.input_tokens if usage else None, usage.output_tokens if usage else None
