from sqlalchemy import select

from app.db.models import WorkspaceSettings


def defaults(workspace_id, settings):
    return WorkspaceSettings(
        workspace_id=workspace_id,
        small_model=settings.small_model,
        large_model=settings.large_model,
        semantic_similarity_threshold=settings.answer_cache_similarity_threshold,
        cache_ttl_seconds=settings.answer_cache_ttl_seconds,
        retrieval_count=settings.chat_retrieval_top_k,
        context_token_limit=settings.chat_context_token_limit,
        output_token_limit=settings.llm_max_tokens,
        request_budget_usd=settings.router_request_budget_usd,
    )


async def get_or_create_workspace_settings(db, workspace_id, settings):
    row = await db.scalar(select(WorkspaceSettings).where(WorkspaceSettings.workspace_id == workspace_id))
    if row is None:
        row = defaults(workspace_id, settings)
        db.add(row)
        await db.flush()
    return row


def apply_workspace_settings(settings, row):
    return settings.model_copy(update={
        "small_model": row.small_model,
        "large_model": row.large_model,
        "answer_cache_similarity_threshold": row.semantic_similarity_threshold,
        "answer_cache_ttl_seconds": row.cache_ttl_seconds,
        "chat_retrieval_top_k": row.retrieval_count,
        "chat_context_token_limit": row.context_token_limit,
        "llm_max_tokens": row.output_token_limit,
        "router_request_budget_usd": float(row.request_budget_usd),
    })
