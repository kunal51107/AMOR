from google import genai
from google.genai import types
import httpx

from .base import TokenResult
from .http import sdk_http


class GeminiAdapter:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport

    async def complete(self, key: str, model: str, system: str, message: str, limit: int, timeout: float) -> TokenResult:
        options = types.HttpOptions(
            base_url="https://generativelanguage.googleapis.com",
            timeout=max(1, int(timeout * 1000)),
            retry_options=types.HttpRetryOptions(attempts=1),
            httpx_async_client=sdk_http(timeout, self.transport),
        )
        config = types.GenerateContentConfig(
            system_instruction=system, response_mime_type="application/json", max_output_tokens=limit,
        )
        model_id = model.removeprefix("models/")
        if model_id == "gemini-3.8-flash" or model_id.startswith("gemini-3.8-flash-"):
            config.thinking_config = types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)
        elif model_id.startswith(("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")):
            config.thinking_config = types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)
        async with genai.Client(api_key=key, vertexai=False, http_options=options).aio as client:
            response = await client.models.generate_content(model=model, contents=message, config=config)
        usage = response.usage_metadata
        inputs = usage.prompt_token_count if usage else None
        total = usage.total_token_count if usage else None
        outputs = max(0, total - inputs) if total is not None and inputs is not None else None
        return response.text or "", inputs, outputs
