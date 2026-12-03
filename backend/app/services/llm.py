import asyncio
from time import perf_counter
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.errors import AppError
from app.services.model_router import RoutingDecision, model_cost


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


@dataclass(frozen=True)
class ProviderResult:
    response: object
    tier: Literal["small", "large"]
    configured_model: str
    attempts: list[dict]
    fallback_reason: str | None


class LLMService:
    """LiteLLM provider adapter with bounded retries and downward fallback."""
    def __init__(self, settings: Settings):
        self.settings = settings

    def _kwargs(self, messages, tier):
        kwargs = {
            "model": getattr(self.settings, f"{tier}_model"),
            "messages": [message.model_dump() for message in messages],
            "timeout": self.settings.llm_timeout_seconds,
            "max_tokens": self.settings.llm_max_tokens,
            "num_retries": 0,
        }
        api_key = getattr(self.settings, f"{tier}_model_api_key").get_secret_value()
        api_base = getattr(self.settings, f"{tier}_model_api_base")
        if api_key:
            kwargs["api_key"] = api_key
        if api_base:
            kwargs["api_base"] = api_base
        return kwargs

    @staticmethod
    def _failure_kind(exc):
        name = type(exc).__name__.lower()
        if "ratelimit" in name:
            return "rate_limit"
        if "timeout" in name:
            return "timeout"
        if any(term in name for term in (
            "serviceunavailable", "apiconnection", "internalserver", "notfound", "modelnotfound",
        )):
            return "unavailable"
        return "provider_error"

    async def _attempt_tier(self, messages, tier, attempts):
        from litellm import acompletion

        last = None
        for number in range(1, self.settings.provider_max_attempts + 1):
            started = perf_counter()
            try:
                response = await acompletion(**self._kwargs(messages, tier))
                usage = getattr(response, "usage", None)
                hidden = getattr(response, "_hidden_params", {}) or {}
                attempts.append({"tier": tier, "model": getattr(self.settings, f"{tier}_model"),
                                 "attempt": number, "outcome": "success",
                                 "latency_ms": round((perf_counter() - started) * 1000),
                                 "input_tokens": getattr(usage, "prompt_tokens", None),
                                 "output_tokens": getattr(usage, "completion_tokens", None),
                                 "provider_cost": hidden.get("response_cost")})
                return response
            except Exception as exc:
                last = exc
                kind = self._failure_kind(exc)
                attempts.append({"tier": tier, "model": getattr(self.settings, f"{tier}_model"),
                                 "attempt": number, "outcome": kind,
                                 "latency_ms": round((perf_counter() - started) * 1000)})
                retryable = kind in ("rate_limit", "timeout", "unavailable")
                if not retryable or number >= self.settings.provider_max_attempts:
                    break
                await asyncio.sleep(self.settings.provider_retry_base_seconds * (2 ** (number - 1)))
        return last

    async def complete(self, messages: list[ChatMessage], decision: RoutingDecision):
        if not messages:
            raise ValueError("Messages are required")
        attempts: list[dict] = []
        result = await self._attempt_tier(messages, decision.tier, attempts)
        if not isinstance(result, Exception):
            return ProviderResult(result, decision.tier, decision.model, attempts, None)

        failure = self._failure_kind(result)
        fallback_reason = None
        if decision.fallback_allowed and failure in ("rate_limit", "timeout", "unavailable"):
            small_cost = model_cost(
                self.settings, "small", decision.estimated_input_tokens, decision.estimated_output_tokens,
            )
            available = min(decision.request_budget_usd, decision.workspace_remaining_usd)
            small_capacity = self.settings.small_model_context_tokens - self.settings.llm_max_tokens - 128
            if small_cost <= available and decision.estimated_input_tokens <= small_capacity:
                fallback_reason = f"large model {failure}; retried with the budget-eligible small model"
                fallback = await self._attempt_tier(messages, "small", attempts)
                if not isinstance(fallback, Exception):
                    return ProviderResult(fallback, "small", self.settings.small_model, attempts, fallback_reason)
                result = fallback

        kind = self._failure_kind(result)
        error = None
        if kind == "rate_limit":
            error = AppError("model_rate_limited", "The selected model is rate limited after bounded retries.", 429)
        elif kind == "timeout":
            error = AppError("model_timeout", "The selected model timed out after bounded retries.", 504)
        else:
            error = AppError("model_unavailable", "The selected model is unavailable after bounded retries.", 502)
        error.provider_attempts = attempts
        error.fallback_reason = fallback_reason
        raise error from result
