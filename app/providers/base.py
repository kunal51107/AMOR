import asyncio
import json
from collections.abc import Callable
from typing import Protocol

from ..budget import Budget, BudgetExhausted, estimate_tokens
from ..config import LiveProvider, Settings
from ..legacy_providers import Task, parse_output
from ..network import ServiceError
from ..schemas import Schema

TokenResult = tuple[str, int | None, int | None]
KeyResolver = Callable[[], str]


class Adapter(Protocol):
    async def complete(self, key: str, model: str, system: str, message: str, limit: int, timeout: float) -> TokenResult: ...


def classify(error: Exception) -> str:
    if isinstance(error, ServiceError):
        return error.code
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    if not isinstance(status, int):
        status = None
    code = getattr(error, "code", None)
    if isinstance(code, str) and code in {"insufficient_quota", "billing_hard_limit_reached", "credit_balance_too_low"}:
        return "quota_exhausted"
    if status in {401, 403}:
        return "authentication_or_access_denied"
    if status in {402, 432, 433}:
        return "quota_exhausted"
    if status == 429:
        return "rate_limit_or_quota"
    if status in {400, 404, 422}:
        if "credit balance" in str(error).lower() or "quota" in str(error).lower():
            return "quota_exhausted"
        return "invalid_request_or_model"
    if isinstance(error, TimeoutError) or "Timeout" in type(error).__name__:
        return "timeout"
    if isinstance(status, int) and status >= 500:
        return "provider_unavailable"
    if "Connection" in type(error).__name__ or "Connect" in type(error).__name__:
        return "network_error"
    return "invalid_model_output"


class ConnectionProbe(Schema):
    connected: bool


PROBE = Task("connection_test", "Return a JSON object with connected set to true.", ConnectionProbe, 128)


class BoundProvider:
    def __init__(self, name: LiveProvider, model: str, adapter: Adapter, key: KeyResolver, settings: Settings):
        self.name, self.model, self.adapter, self.key, self.settings = name, model, adapter, key, settings

    async def generate(self, task: Task, data: dict, budget: Budget) -> Schema:
        prompt = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        system = task.system()
        estimated = estimate_tokens(system + prompt) + 32
        timeout = min(self.settings.request_timeout_seconds, budget.time_left())
        if timeout <= 0:
            raise BudgetExhausted("Execution deadline reached")
        key = self.key()
        budget.start_model(estimated, task.output_tokens)
        try:
            async with asyncio.timeout(timeout):
                content, input_tokens, output_tokens = await self.adapter.complete(
                    key, self.model, system, prompt, task.output_tokens, timeout,
                )
        except asyncio.CancelledError:
            budget.record_model(estimated, 0, estimated=True)
            raise
        except Exception as error:
            budget.record_model(estimated, 0, estimated=True)
            raise ServiceError(self.name, classify(error)) from None
        try:
            measured = input_tokens is not None and output_tokens is not None
            budget.record_model(
                input_tokens if input_tokens is not None else estimated,
                output_tokens if output_tokens is not None else estimate_tokens(content),
                estimated=not measured,
            )
            if key in content:
                raise ServiceError(self.name, "invalid_model_output")
            return parse_output(task, self.name, content)
        finally:
            del key
