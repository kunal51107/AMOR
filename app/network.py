import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable

import httpx

from .budget import Budget, BudgetExhausted
from .config import Settings


class ServiceError(Exception):
    def __init__(self, service: str, code: str):
        self.service = service
        self.code = code
        super().__init__(f"{service}: {code}")


def retry_delay(response: httpx.Response | None, attempt: int) -> float:
    retry_after = response.headers.get("Retry-After") if response is not None else None
    if retry_after:
        try:
            return max(0, float(retry_after))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return 0.5 * (2 ** attempt)


class Network:
    def __init__(self, client: httpx.AsyncClient, settings: Settings):
        self.client = client
        self.settings = settings

    async def request(
        self, service: str, budget: Budget, method: str, url: str, *,
        before: Callable[[], None], on_failure: Callable[[], None] | None = None,
        minimum_retry_delay: float = 0, on_throttle: Callable[[float], None] | None = None, **kwargs,
    ) -> httpx.Response:
        for attempt in range(self.settings.retries + 1):
            timeout = min(budget.time_left(), self.settings.request_timeout_seconds)
            if timeout <= 0:
                raise BudgetExhausted("Execution deadline reached")
            before()
            response = None
            retryable = True
            try:
                async with asyncio.timeout(timeout):
                    response = await self.client.request(method, url, timeout=timeout, **kwargs)
                status = response.status_code
                if response.is_success:
                    return response
                if status in {401, 403}:
                    code = "authentication_or_access_denied"
                elif status in {402, 432, 433}:
                    code = "quota_exhausted"
                elif status == 429:
                    code = "rate_limit_or_quota"
                    if service == "gemini":
                        try:
                            details = response.json().get("error", {}).get("details") or []
                            if any(item.get("@type", "").endswith("QuotaFailure") for item in details):
                                code = "quota_exhausted"
                        except (ValueError, AttributeError, TypeError):
                            pass
                elif status in {400, 404, 422}:
                    code = "invalid_request_or_model"
                else:
                    code = f"http_{status}"
                retryable = code != "quota_exhausted" and (status in {408, 429} or 500 <= status < 600)
            except (TimeoutError, httpx.TimeoutException):
                code = "timeout"
            except httpx.RequestError:
                code = "network_error"
            except asyncio.CancelledError:
                if on_failure:
                    on_failure()
                raise
            if on_failure:
                on_failure()
            delay = max(minimum_retry_delay, retry_delay(response, attempt))
            if on_throttle and response is not None and response.status_code == 429:
                on_throttle(delay)
            if not retryable or attempt == self.settings.retries or delay >= budget.time_left():
                raise ServiceError(service, code)
            await asyncio.sleep(delay)
        raise AssertionError("Retry loop must return or raise")
