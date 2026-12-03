import re
from app.services.retrieval_policy import SYNTHESIS
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from litellm import token_counter

from app.core.config import Settings
from app.core.errors import AppError

Tier = Literal["small", "large"]

COMPLEXITY_TERMS = re.compile(
    r"\b(compare|contrast|analy[sz]e|synthesi[sz]e|evaluate|trade[- ]?offs?|"
    r"implications?|relationships?|across|differences?|similarities|why|how)\b",
    re.IGNORECASE,
)
DEPENDENCY_TERMS = re.compile(
    r"\b(previous|earlier|above|before|that answer|those|them|it|continue|follow[- ]?up)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RoutingDecision:
    tier: Tier
    model: str
    reason: str
    reasons: list[str]
    estimated_input_tokens: int
    estimated_output_tokens: int
    estimated_cost_usd: float
    request_budget_usd: float
    workspace_remaining_usd: float
    complexity_score: int
    signals: dict
    fallback_allowed: bool

    def as_metadata(self) -> dict:
        return {
            "router_version": self.signals["router_version"],
            "selected_tier": self.tier,
            "selected_model": self.model,
            "reason": self.reason,
            "reasons": self.reasons,
            "estimated_input_tokens": self.estimated_input_tokens,
            "estimated_output_tokens": self.estimated_output_tokens,
            "estimated_request_cost_usd": self.estimated_cost_usd,
            "request_budget_usd": self.request_budget_usd,
            "workspace_remaining_usd": self.workspace_remaining_usd,
            "complexity_score": self.complexity_score,
            "signals": self.signals,
            "fallback_allowed": self.fallback_allowed,
        }


def model_cost(settings: Settings, tier: Tier, input_tokens: int, output_tokens: int) -> float:
    input_rate = getattr(settings, f"{tier}_model_input_cost_per_million")
    output_rate = getattr(settings, f"{tier}_model_output_cost_per_million")
    return round((input_tokens * input_rate + output_tokens * output_rate) / 1_000_000, 8)


def _count(settings: Settings, text: str) -> int:
    try:
        return token_counter(model=settings.small_model, text=text)
    except Exception:
        return max(1, (len(text) + 2) // 3)


def route_model(question: str, history, points, settings: Settings,
                request_budget_usd: float, workspace_remaining_usd: Decimal,
                assembled_input_tokens: int | None = None, resolved_question: str | None = None) -> RoutingDecision:
    context_texts = [str((point.payload or {}).get("text", "")) for point in points]
    context_tokens = sum(_count(settings, text) for text in context_texts)
    history_tokens = sum(_count(settings, f"{turn.question}\n{turn.answer}") for turn in history)
    question_tokens = _count(settings, question)
    estimated_input = question_tokens + min(context_tokens, settings.chat_context_token_limit) + min(
        history_tokens, settings.chat_history_token_limit) + 256
    if assembled_input_tokens is not None:
        estimated_input = assembled_input_tokens
    document_count = len({str((point.payload or {}).get("document_id")) for point in points
                          if (point.payload or {}).get("document_id")})
    scores = [float(point.score) for point in points if (point.payload or {}).get("dense_similarity", point.score) is not None]
    average_relevance = sum(scores) / len(scores) if scores else 0.0
    complexity_matches = sorted({match.lower() for match in COMPLEXITY_TERMS.findall(question)})
    sentence_count = len([part for part in re.split(r"[.!?]+", question) if part.strip()])
    conversation_dependency = bool(history) and bool(DEPENDENCY_TERMS.search(question))

    score = 0
    reasons: list[str] = []
    if len(question) >= settings.router_question_length_threshold:
        score += 1
        reasons.append("question exceeds the configured length threshold")
    if len(complexity_matches) >= settings.router_complexity_signal_threshold:
        score += 2
        reasons.append("question contains multiple analysis or synthesis signals")
    elif complexity_matches:
        score += 1
        reasons.append("question contains a complexity signal")
    if sentence_count >= 3:
        score += 1
        reasons.append("question contains several clauses or sentences")
    if document_count >= settings.router_multi_document_minimum and SYNTHESIS.search(resolved_question or question):
        score += 2
        reasons.append("question requests synthesis and retrieved evidence spans multiple documents")
    if conversation_dependency:
        score += 1
        reasons.append("question depends on prior conversation context")
    if context_tokens >= settings.router_context_token_threshold:
        score += 1
        reasons.append("retrieved context exceeds the configured synthesis threshold")
    if scores and average_relevance < settings.router_low_relevance_threshold:
        score = max(0, score - 1)
        reasons.append("retrieval relevance is low, so a larger model is not favored")

    small_capacity = settings.small_model_context_tokens - settings.llm_max_tokens - 128
    large_capacity = settings.large_model_context_tokens - settings.llm_max_tokens - 128
    small_fits = estimated_input <= small_capacity
    large_fits = estimated_input <= large_capacity
    wants_large = score >= settings.router_large_score_threshold
    if not small_fits:
        wants_large = True
        reasons.append("estimated prompt exceeds the small model context limit")
    if not large_fits:
        reasons.append("context will be trimmed to the selected model limit")

    request_budget = float(request_budget_usd)
    workspace_remaining = max(0.0, float(workspace_remaining_usd))
    available = min(request_budget, workspace_remaining)
    small_attempt_cost = model_cost(settings, "small", estimated_input, settings.llm_max_tokens)
    large_attempt_cost = model_cost(settings, "large", estimated_input, settings.llm_max_tokens)
    small_cost = round(small_attempt_cost * settings.provider_max_attempts, 8)
    large_cost = round(large_attempt_cost * settings.provider_max_attempts, 8)
    if settings.provider_large_to_small_fallback and estimated_input <= small_capacity:
        large_cost = round(large_cost + small_cost, 8)
    if small_cost > available:
        raise AppError(
            "budget_exceeded",
            f"The estimated small-model request cost (${small_cost:.6f}) exceeds the available budget (${available:.6f}).",
            402,
        )

    tier: Tier = "small"
    if wants_large and large_cost <= available:
        tier = "large"
        reasons.append("complexity threshold was met and the large model fits both budgets")
    elif wants_large:
        reasons.append("large model was eligible by complexity but exceeds the available budget; using small")
    else:
        reasons.append("straightforward request remains on the small model")

    cost = large_cost if tier == "large" else small_cost
    signals = {
        "router_version": settings.router_version,
        "question_characters": len(question),
        "assembled_input_tokens": assembled_input_tokens,
        "conversation_resolution_used": resolved_question is not None and resolved_question != question,
        "question_tokens": question_tokens,
        "sentence_count": sentence_count,
        "complexity_terms": complexity_matches,
        "conversation_dependency": conversation_dependency,
        "history_turns": len(history),
        "history_tokens": history_tokens,
        "retrieved_chunks": len(points),
        "retrieved_documents": document_count,
        "retrieved_context_tokens": context_tokens,
        "average_relevance": round(average_relevance, 6),
        "small_context_fits": small_fits,
        "large_context_fits": large_fits,
        "small_per_attempt_cost_usd": small_attempt_cost,
        "large_per_attempt_cost_usd": large_attempt_cost,
        "small_bounded_request_cost_usd": small_cost,
        "large_bounded_request_cost_usd": large_cost,
    }
    return RoutingDecision(
        tier=tier, model=getattr(settings, f"{tier}_model"), reason="; ".join(reasons), reasons=reasons,
        estimated_input_tokens=estimated_input, estimated_output_tokens=settings.llm_max_tokens,
        estimated_cost_usd=cost, request_budget_usd=request_budget,
        workspace_remaining_usd=workspace_remaining, complexity_score=score, signals=signals,
        fallback_allowed=tier == "large" and settings.provider_large_to_small_fallback,
    )


def finalize_route(decision: RoutingDecision, prompt_tokens: int, settings: Settings):
    """Reprice the assembled prompt; return (decision, tier_changed)."""
    available = min(decision.request_budget_usd, decision.workspace_remaining_usd)

    def bounded_cost(tier: Tier) -> float:
        cost = model_cost(settings, tier, prompt_tokens, settings.llm_max_tokens) * settings.provider_max_attempts
        small_capacity = settings.small_model_context_tokens - settings.llm_max_tokens - 128
        if (tier == "large" and settings.provider_large_to_small_fallback
                and prompt_tokens <= small_capacity):
            cost += model_cost(settings, "small", prompt_tokens, settings.llm_max_tokens) * settings.provider_max_attempts
        return round(cost, 8)

    cost = bounded_cost(decision.tier)
    if cost <= available:
        return replace(
            decision, estimated_input_tokens=prompt_tokens, estimated_cost_usd=cost,
            fallback_allowed=(decision.tier == "large" and settings.provider_large_to_small_fallback
                              and prompt_tokens <= settings.small_model_context_tokens - settings.llm_max_tokens - 128),
        ), False
    if decision.tier == "large":
        small_cost = bounded_cost("small")
        if small_cost <= available:
            reason = "assembled large-model prompt exceeded the available budget; rebuilt for the small model"
            return replace(
                decision, tier="small", model=settings.small_model,
                reason=f"{decision.reason}; {reason}", reasons=[*decision.reasons, reason],
                estimated_input_tokens=prompt_tokens, estimated_cost_usd=small_cost,
                fallback_allowed=False,
            ), True
    raise AppError(
        "budget_exceeded",
        f"The assembled prompt's bounded cost (${cost:.6f}) exceeds the available budget (${available:.6f}).",
        402,
    )
