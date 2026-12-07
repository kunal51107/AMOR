import math
import time

from .config import Settings
from .schemas import Limits, ResearchRequest, Usage


class BudgetExhausted(Exception):
    """An operation would exceed a run limit."""


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text.encode("utf-8")) / 3))


class Budget:
    def __init__(self, request: ResearchRequest, settings: Settings):
        tokens = min(request.max_tokens or settings.max_execution_tokens, settings.max_execution_tokens)
        seconds = min(request.max_seconds or settings.max_execution_seconds, settings.max_execution_seconds)
        rounds = settings.max_reflection_rounds if request.reflection_limit is None else request.reflection_limit
        self.limits = Limits(
            tokens=tokens,
            report_tokens=min(settings.reserved_report_tokens, tokens // 3) if request.max_tokens
            else settings.reserved_report_tokens,
            model_calls=min(request.max_model_calls or settings.max_model_calls, settings.max_model_calls),
            retrieval_calls=min(
                request.max_retrieval_calls or settings.max_retrieval_calls, settings.max_retrieval_calls
            ),
            retrieval_results=min(
                request.max_retrieval_results or settings.max_retrieval_results, settings.max_retrieval_results
            ),
            seconds=seconds,
            report_seconds=min(settings.reserved_report_seconds, seconds / 4),
            reflection_rounds=min(rounds, settings.max_reflection_rounds),
        )
        self.started = time.monotonic()
        self.usage = Usage(
            remaining_tokens=tokens,
            remaining_work_tokens=tokens - self.limits.report_tokens,
            remaining_seconds=seconds,
        )

    def time_left(self, *, report: bool = False) -> float:
        reserve = 0 if report else self.limits.report_seconds
        return max(0.0, self.limits.seconds - (time.monotonic() - self.started) - reserve)

    def work_tokens(self) -> int:
        return max(0, self.limits.tokens - self.limits.report_tokens - self.usage.total_tokens)

    def can_model(self, input_tokens: int, output_tokens: int, *, calls: int = 1) -> bool:
        return (
            self.work_tokens() >= input_tokens + output_tokens
            and self.usage.model_calls + calls <= self.limits.model_calls
            and self.time_left() > 0
        )

    def start_model(self, input_tokens: int, output_tokens: int) -> None:
        if not self.can_model(input_tokens, output_tokens):
            raise BudgetExhausted("Model budget exhausted")
        self.usage.model_calls += 1

    def record_model(self, input_tokens: int, output_tokens: int, *, estimated: bool) -> None:
        self.usage.input_tokens += input_tokens
        self.usage.output_tokens += output_tokens
        self.usage.total_tokens += input_tokens + output_tokens
        if estimated:
            self.usage.estimated_attempts += 1
        else:
            self.usage.measured_attempts += 1

    def start_retrieval(self) -> None:
        if self.usage.retrieval_calls >= self.limits.retrieval_calls or self.time_left() <= 0:
            raise BudgetExhausted("Retrieval call or time budget exhausted")
        self.usage.retrieval_calls += 1

    def remaining_results(self) -> int:
        return self.limits.retrieval_results - self.usage.retrieved_results

    def accept_results(self, count: int) -> int:
        accepted = min(count, self.remaining_results())
        self.usage.retrieved_results += accepted
        return accepted

    def snapshot(self) -> Usage:
        return self.usage.model_copy(update={
            "latency_seconds": round(time.monotonic() - self.started, 4),
            "remaining_tokens": max(0, self.limits.tokens - self.usage.total_tokens),
            "remaining_work_tokens": self.work_tokens(),
            "remaining_seconds": round(self.time_left(report=True), 4),
            "token_overrun": max(0, self.usage.total_tokens - self.limits.tokens),
        })
