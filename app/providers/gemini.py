import asyncio
import logging

import httpx
from google import genai
from google.genai import errors, types

from ..network import ServiceError
from .base import TokenResult, classify
from .http import sdk_http

logger = logging.getLogger(__name__)

GOOGLE_STATUSES = {
    "ABORTED", "CANCELLED", "DEADLINE_EXCEEDED", "FAILED_PRECONDITION", "INTERNAL", "INVALID_ARGUMENT",
    "NOT_FOUND", "PERMISSION_DENIED", "RESOURCE_EXHAUSTED", "UNAUTHENTICATED", "UNAVAILABLE", "UNIMPLEMENTED",
}


def rejection(error: errors.APIError) -> tuple[str, str]:
    # Provider text can echo input. Use it to identify the cause, but only emit fixed messages.
    message = error.message.lower() if isinstance(error.message, str) else ""
    data = error.details if isinstance(error.details, dict) else {}
    body = data.get("error", data)
    details = body.get("details") if isinstance(body, dict) else None
    reasons = set()
    quota_failure = False
    for item in details if isinstance(details, list) else []:
        if not isinstance(item, dict):
            continue
        if item.get("@type") == "type.googleapis.com/google.rpc.ErrorInfo" and isinstance(item.get("reason"), str):
            reasons.add(item["reason"])
        if item.get("@type") == "type.googleapis.com/google.rpc.QuotaFailure":
            quota_failure = True

    if reasons & {"API_KEY_INVALID", "API_KEY_EXPIRED"} or "api key not valid" in message or error.code == 401:
        return "invalid_api_key", "Gemini rejected the API key as invalid or expired."
    if error.code == 403:
        return "authentication_or_access_denied", "The API key or project lacks permission to use Gemini."
    if error.code == 404 or reasons & {"MODEL_NOT_FOUND", "MODEL_NOT_SUPPORTED"} or "not supported for generatecontent" in message:
        return "invalid_model", "The requested model is unavailable for this project or API endpoint."
    if error.code == 402 or quota_failure or reasons & {"QUOTA_EXCEEDED", "BILLING_HARD_LIMIT_REACHED"}:
        return "quota_exhausted", "The Gemini project exceeded its quota or billing limit."
    if error.code == 429:
        if "exceeded your current quota" in message or "quota exceeded" in message:
            return "quota_exhausted", "The Gemini project exceeded its quota."
        return "rate_limit_or_quota", "Gemini throttled the request."
    if error.code in {408, 504}:
        return "timeout", "Gemini did not respond before the deadline."
    if error.code >= 500:
        return "provider_unavailable", "Gemini reported a temporary service failure."
    if error.status == "FAILED_PRECONDITION":
        if "user location is not supported" in message:
            return "location_restricted", "User location is not supported for the API use."
        if "free tier" in message and any(location in message for location in ("country", "location", "region")):
            return "location_restricted", "The Gemini API Free Tier is unavailable from the request location."
        if "billing" in message or "BILLING_DISABLED" in reasons:
            return "billing_required", "Google requires a change to the Gemini project's billing configuration."
        return "provider_precondition", "Google rejected a prerequisite for this project or request origin."
    if "thinking level" in message or "thinkingconfig" in message:
        return "invalid_request", "Gemini rejected the thinking configuration."
    if any(field in message for field in ("responseschema", "responsejsonschema", "response schema", "json schema", "responsemimetype")):
        return "invalid_request", "Gemini rejected the JSON response configuration."
    if "maxoutputtokens" in message or "max_output_tokens" in message:
        return "invalid_request", "Gemini rejected the output token limit."
    return "invalid_request", "Gemini rejected the request parameters."


class GeminiAdapter:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport

    async def _request(
        self, key: str, model: str, message: str, timeout: float, config: types.GenerateContentConfig, operation: str,
    ) -> types.GenerateContentResponse:
        options = types.HttpOptions(
            base_url="https://generativelanguage.googleapis.com",
            timeout=max(1, int(timeout * 1000)),
            retry_options=types.HttpRetryOptions(attempts=1),
            httpx_async_client=sdk_http(timeout, self.transport),
        )
        try:
            async with genai.Client(api_key=key, vertexai=False, http_options=options).aio as client:
                return await client.models.generate_content(model=model, contents=message, config=config)
        except errors.APIError as error:
            code, diagnostic = rejection(error)
            status = error.status if isinstance(error.status, str) and error.status in GOOGLE_STATUSES else "UNKNOWN"
            logger.warning("Gemini %s failed (HTTP %s, %s, %s): %s", operation, error.code, status, code, diagnostic)
            raise ServiceError("gemini", code) from None

    async def probe(self, key: str, model: str, timeout: float) -> None:
        try:
            async with asyncio.timeout(timeout):
                response = await self._request(key, model, "Reply with OK.", timeout,
                                               types.GenerateContentConfig(max_output_tokens=64), "connection check")
        except ServiceError:
            raise
        except Exception as error:
            raise ServiceError("gemini", classify(error)) from None
        if (response.text or "").strip().rstrip(".!").casefold() != "ok":
            raise ServiceError("gemini", "invalid_model_output")

    async def complete(self, key: str, model: str, system: str, message: str, limit: int, timeout: float) -> TokenResult:
        config = types.GenerateContentConfig(
            system_instruction=system, response_mime_type="application/json", max_output_tokens=limit,
        )
        model_id = model.removeprefix("models/")
        if model_id == "gemini-3.8-flash" or model_id.startswith("gemini-3.8-flash-"):
            config.thinking_config = types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)
        elif model_id.startswith(("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")):
            config.thinking_config = types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)
        response = await self._request(key, model, message, timeout, config, "generation")
        usage = response.usage_metadata
        inputs = usage.prompt_token_count if usage else None
        total = usage.total_token_count if usage else None
        outputs = max(0, total - inputs) if total is not None and inputs is not None else None
        return response.text or "", inputs, outputs
