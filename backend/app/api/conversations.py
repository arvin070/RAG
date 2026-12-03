from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID
import time

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from starlette.concurrency import run_in_threadpool

from app.api.authorization import CurrentUser, Database, WorkspaceAccess
from app.api.chat_schemas import (ConversationDetail, ConversationInput, ConversationList,
                                 ConversationOutput, QuestionInput, TurnOutput)
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.conversations import Conversation, ConversationTurn
from app.db.documents import Document, DocumentVersion
from app.db.models import Workspace, WorkspaceMembership
from app.db.usage import ModelPrice
from app.services.chat_context import assemble_context
from app.services.answer_cache import (AnswerCache, active_versions, build_scope, digest,
                                       sources_available)
from app.services.retrieval_policy import resolve_question, citation_metadata
from app.services.context_optimizer import optimize_chunks
from app.services.document_vectors import search_active_chunks
from app.services.model_router import finalize_route, model_cost, route_model
from app.services.singleflight import SharedGeneration, SingleFlight
from app.services.usage_accounting import UsageTracker
from app.services.workspace_settings import apply_workspace_settings, get_or_create_workspace_settings

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Document chat"])


async def conversation_for(db, access, user, conversation_id, lock=False):
    statement = select(Conversation).where(Conversation.id == conversation_id,
        Conversation.workspace_id == access.id, Conversation.created_by == user.id)
    if lock:
        statement = statement.with_for_update(nowait=True)
    try:
        conversation = await db.scalar(statement.execution_options(populate_existing=lock))
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03":
            raise AppError("conversation_busy", "This conversation is handling another request. Try again shortly.", 409) from exc
        raise
    if conversation is None:
        raise AppError("conversation_not_found", "Conversation not found.", 404)
    return conversation


async def ensure_current_access(db, access, revision, lock=False, cache_generation=None):
    membership_query = select(WorkspaceMembership.user_id, WorkspaceMembership.role, WorkspaceMembership.created_at).where(
        WorkspaceMembership.workspace_id == access.id, WorkspaceMembership.user_id == access.membership.user_id)
    revision_query = select(Workspace.corpus_revision, Workspace.cache_generation).where(Workspace.id == access.id)
    if lock:
        membership_query = membership_query.with_for_update(read=True)
        revision_query = revision_query.with_for_update(read=True)
    membership = (await db.execute(membership_query)).first()
    if (membership is None or membership.role != access.membership.role
            or membership.created_at != access.membership.created_at):
        raise AppError("workspace_not_found", "Workspace access is no longer available.", 404)
    current = (await db.execute(revision_query)).first()
    if current is None or current.corpus_revision != revision:
        raise AppError("corpus_changed", "Documents changed while answering. Please ask again using the current documents.", 409)
    if cache_generation is not None and current.cache_generation != cache_generation:
        raise AppError("cache_cleared", "The workspace cache was cleared while answering. Please retry.", 409)


async def lock_workspace_budget(db, access, revision):
    workspace = await db.scalar(select(Workspace).where(Workspace.id == access.id)
                                .execution_options(populate_existing=True))
    if workspace is None or workspace.corpus_revision != revision:
        raise AppError("corpus_changed", "Documents changed while answering. Please retry.", 409)
    now = datetime.now(timezone.utc)
    period_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if workspace.budget_period_start < period_start:
        workspace.budget_period_start = period_start
        workspace.budget_spent_usd = Decimal("0")
    return workspace, max(Decimal("0"), workspace.monthly_budget_usd - workspace.budget_spent_usd
                          - workspace.budget_reserved_usd)


async def priced_settings(db, workspace_id, settings):
    updates = {}
    today = datetime.now(timezone.utc).date()
    for tier in ("small", "large"):
        model = getattr(settings, f"{tier}_model")
        price = await db.scalar(select(ModelPrice).where(
            ModelPrice.workspace_id == workspace_id, ModelPrice.model == model,
            ModelPrice.currency == "USD", ModelPrice.effective_date <= today,
        ).order_by(ModelPrice.effective_date.desc()).limit(1))
        if price:
            updates[f"{tier}_model_input_cost_per_million"] = float(price.input_per_million)
            updates[f"{tier}_model_output_cost_per_million"] = float(price.output_per_million)
    return settings.model_copy(update=updates) if updates else settings


@router.get("/chat/documents")
async def selectable_documents(access: WorkspaceAccess, db: Database,
    offset: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=200)):
    statement = select(Document.id, DocumentVersion.filename, DocumentVersion.number).join(
        DocumentVersion, (DocumentVersion.document_id == Document.id) & (DocumentVersion.number == Document.active_version),
    ).where(Document.workspace_id == access.id, DocumentVersion.workspace_id == access.id,
            Document.deleted_at.is_(None), DocumentVersion.state == "ready")
    rows = (await db.execute(statement.order_by(DocumentVersion.filename, Document.id).offset(offset).limit(limit))).all()
    total = await db.scalar(select(func.count()).select_from(statement.subquery()))
    return {"items": [{"id": row.id, "filename": row.filename, "version": row.number} for row in rows], "total": total}


@router.post("/conversations", response_model=ConversationOutput, status_code=201)
async def create_conversation(data: ConversationInput, access: WorkspaceAccess, user: CurrentUser, db: Database):
    conversation = Conversation(workspace_id=access.id, created_by=user.id, title=data.title)
    db.add(conversation)
    await db.commit()
    return conversation


@router.get("/conversations", response_model=ConversationList)
async def list_conversations(access: WorkspaceAccess, user: CurrentUser, db: Database,
    offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100)):
    statement = select(Conversation).where(Conversation.workspace_id == access.id, Conversation.created_by == user.id)
    total = await db.scalar(select(func.count()).select_from(statement.subquery()))
    items = (await db.scalars(statement.order_by(Conversation.updated_at.desc(), Conversation.id).offset(offset).limit(limit))).all()
    return ConversationList(items=[ConversationOutput.model_validate(item) for item in items], total=total)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(conversation_id: UUID, access: WorkspaceAccess, user: CurrentUser, db: Database,
    before: int | None = Query(default=None, ge=1), limit: int = Query(default=50, ge=1, le=100)):
    conversation = await conversation_for(db, access, user, conversation_id)
    statement = select(ConversationTurn).where(ConversationTurn.workspace_id == access.id,
                                              ConversationTurn.conversation_id == conversation.id)
    if before is not None:
        statement = statement.where(ConversationTurn.sequence < before)
    turns = list((await db.scalars(statement.order_by(ConversationTurn.sequence.desc()).limit(limit + 1))).all())
    return ConversationDetail(**ConversationOutput.model_validate(conversation).model_dump(),
        turns=[TurnOutput.model_validate(turn) for turn in reversed(turns[:limit])], has_more=len(turns) > limit)


@router.patch("/conversations/{conversation_id}", response_model=ConversationOutput)
async def rename_conversation(conversation_id: UUID, data: ConversationInput,
    access: WorkspaceAccess, user: CurrentUser, db: Database):
    conversation = await conversation_for(db, access, user, conversation_id, lock=True)
    conversation.title = data.title
    conversation.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return conversation


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: UUID, access: WorkspaceAccess, user: CurrentUser, db: Database):
    conversation = await conversation_for(db, access, user, conversation_id, lock=True)
    await db.delete(conversation)
    await db.commit()
    return Response(status_code=204)


@router.post("/conversations/{conversation_id}/questions", response_model=TurnOutput)
async def answer_question(conversation_id: UUID, data: QuestionInput, access: WorkspaceAccess,
                          user: CurrentUser, db: Database, request: Request):
    settings = get_settings()
    conversation = await conversation_for(db, access, user, conversation_id)
    workspace_configuration = await get_or_create_workspace_settings(db, access.id, settings)
    settings = apply_workspace_settings(settings, workspace_configuration)
    document_ids = [str(value) for value in data.document_ids] if data.document_ids is not None else None
    request_budget = data.max_cost_usd or settings.router_request_budget_usd
    existing = await db.scalar(select(ConversationTurn).where(
        ConversationTurn.workspace_id == access.id, ConversationTurn.conversation_id == conversation.id,
        ConversationTurn.request_id == data.request_id))
    if existing:
        stored_budget = existing.routing_metadata.get("request_budget_usd")
        if (existing.question != data.question or existing.document_ids != document_ids
                or (stored_budget is not None and float(stored_budget) != float(request_budget))):
            raise AppError("request_id_conflict", "Use a new request ID for a different question or document selection.", 409)
        return existing  # An idempotent replay of a saved turn, not a fresh cache lookup.
    tracker = UsageTracker(request.app.state.session_factory, access.id, user.id, conversation.id, data.request_id)
    await tracker.create()
    request.state.usage_tracker = tracker
    workspace_state = (await db.execute(select(Workspace.corpus_revision, Workspace.cache_generation)
                                        .where(Workspace.id == access.id))).one()
    revision, generation = workspace_state
    history_query = select(ConversationTurn).where(ConversationTurn.workspace_id == access.id,
        ConversationTurn.conversation_id == conversation.id, ConversationTurn.corpus_revision == revision)
    history_query = history_query.where(ConversationTurn.document_ids.is_(None) if document_ids is None
                                       else ConversationTurn.document_ids == document_ids)
    history = list(reversed((await db.scalars(history_query.order_by(ConversationTurn.sequence.desc())
                                             .limit(settings.chat_history_turns))).all()))
    retrieval_question, retrieval_metadata = resolve_question(data.question, history, settings)
    # Metadata authorization comes before every cache path; no vector retrieval here.
    versions = await active_versions(db, access, document_ids)
    scope = build_scope(access, revision, generation, document_ids, history, data.question, settings, request_budget)
    cache = AnswerCache(request.app.state.redis, request.app.state.qdrant, settings, access)
    hit = await cache.exact(scope, versions)
    embedding = None
    embedding_calls = 0
    embedding_tokens = max(1, (len(retrieval_question) + 2) // 3)
    embedding_cost = None
    if hit is None:
        embedding_price = await db.scalar(select(ModelPrice).where(
            ModelPrice.workspace_id == access.id, ModelPrice.model == settings.embedding_model,
            ModelPrice.currency == "USD", ModelPrice.effective_date <= datetime.now(timezone.utc).date(),
        ).order_by(ModelPrice.effective_date.desc()).limit(1))
        embedding_rate = (float(embedding_price.embedding_per_million)
                          if embedding_price and embedding_price.embedding_per_million is not None
                          else settings.embedding_cost_per_million)
        if embedding_rate is not None:
            embedding_cost = round(embedding_tokens * embedding_rate / 1_000_000, 8)
            await tracker.reserve(embedding_cost)
        try:
            embedding = (await request.app.state.embeddings.encode([retrieval_question]))[0]
            embedding_calls = 1
            tracker.accrued_cost = embedding_cost
            tracker.accrued_source = "estimated" if embedding_cost is not None else "unknown"
        except Exception as exc:
            raise AppError("embedding_unavailable", "The embedding service is unavailable. Please retry.", 503) from exc
        hit = await cache.semantic(scope, embedding, versions)
    cache_latency_ms = round((time.perf_counter() - tracker.cache_started) * 1000)
    # TTL is absolute, including the time spent finding the candidate.
    if hit is not None and hit.record.expires_at <= time.time():
        hit = None
    lease = None
    singleflight_fingerprint = digest({
        "eligibility": scope.eligibility, "query": data.question, "request_budget_usd": request_budget,
    })
    singleflight = SingleFlight(request.app.state.redis, access, settings)
    singleflight_outcome = None
    if hit is None:
        singleflight_outcome = await singleflight.acquire_or_wait(singleflight_fingerprint)

    record_to_store = None
    if hit is not None:
        if hit.record.expires_at <= time.time():
            raise AppError("cache_expired", "The cached entry expired during the request. Please retry.", 409)
        answer = hit.record.answer
        sources = [source.model_dump(mode="json") for source in hit.record.sources]
        model = hit.record.original_model
        prompt_tokens = 0
        status = hit.status
        cache_metadata = {"entry_id": str(hit.record.id), "created_at": hit.record.created_at,
                          "expires_at": hit.record.expires_at, "similarity": hit.similarity,
                          "original_query": hit.record.query, "original_model": hit.record.original_model}
        usage_metadata = {"original_generation": hit.record.usage_metadata.get("generation", {}),
                          "request": {"llm_calls": 0, "embedding_calls": embedding_calls}}
        routing_metadata = {
            "selected_model": hit.record.routing_metadata.get("selected_model", hit.record.original_model),
            "selected_tier": hit.record.routing_metadata.get("selected_tier"),
            "reason": "Cache hit reused an eligible completed answer; the model router was not invoked.",
            "estimated_request_cost_usd": 0.0,
            "actual_request_cost_usd": embedding_cost or 0.0,
            "cost_source": "estimated" if embedding_cost is not None else "unknown",
            "request_budget_usd": request_budget,
            "request_budget_remaining_after_usd": request_budget,
            "cache_hit": True,
            "original_routing": hit.record.routing_metadata,
        }
        context_metadata = hit.record.context_metadata
        deduplication_metadata = {"status": "cache_hit", "singleflight_used": False}
        await tracker.reconcile(embedding_cost or 0.0, "estimated" if embedding_cost is not None else "unknown")
    elif singleflight_outcome.status == "shared":
        try:
            shared = SharedGeneration.model_validate(singleflight_outcome.result)
        except Exception as exc:
            raise AppError("singleflight_result_invalid", "The shared generation result was invalid. Please retry.", 503) from exc
        if (shared.eligibility != scope.eligibility or shared.corpus_revision != revision
                or shared.cache_generation != generation or not sources_available(shared, versions)):
            raise AppError("singleflight_result_ineligible", "Documents or access changed while waiting. Please retry.", 409)
        answer = shared.answer
        sources = [source.model_dump(mode="json") for source in shared.sources]
        model = shared.model
        prompt_tokens = 0
        status = "miss"
        cache_metadata = {}
        usage_metadata = {
            "original_generation": shared.usage_metadata.get("generation", {}),
            "request": {"llm_calls": 0, "embedding_calls": embedding_calls},
        }
        routing_metadata = {
            "selected_model": shared.routing_metadata.get("selected_model", shared.model),
            "selected_tier": shared.routing_metadata.get("selected_tier"),
            "reason": "An identical in-flight request supplied this generation; the router and model were not invoked again.",
            "estimated_request_cost_usd": 0.0,
            "actual_request_cost_usd": embedding_cost or 0.0,
            "cost_source": "estimated" if embedding_cost is not None else "unknown",
            "request_budget_usd": request_budget,
            "request_budget_remaining_after_usd": request_budget,
            "singleflight_shared": True,
            "original_routing": shared.routing_metadata,
        }
        context_metadata = shared.context_metadata
        deduplication_metadata = {
            "status": "shared", "singleflight_used": True,
            "fingerprint": singleflight_fingerprint,
            "waited_ms": singleflight_outcome.waited_ms,
        }
        await tracker.reconcile(embedding_cost or 0.0, "estimated" if embedding_cost is not None else "unknown")
    else:
        lease = singleflight_outcome.lease
        if embedding is None:
            try:
                embedding = (await request.app.state.embeddings.encode([retrieval_question]))[0]
                embedding_calls = 1
                tracker.accrued_cost = embedding_cost
                tracker.accrued_source = "estimated" if embedding_cost is not None else "unknown"
            except Exception as exc:
                if lease:
                    await lease.close()
                raise AppError("embedding_unavailable", "The embedding service is unavailable. Please retry.", 503) from exc
        try:
            tracker.retrieval_started = time.perf_counter()
            points, retrieved_revision = await search_active_chunks(db, request.app.state.qdrant, access, embedding,
                limit=settings.chat_retrieval_top_k, document_ids=data.document_ids,
                score_threshold=settings.chat_min_similarity, query_text=retrieval_question,
                settings=settings, metadata=retrieval_metadata)
            retrieval_latency_ms = round((time.perf_counter() - tracker.retrieval_started) * 1000)
        except AppError:
            if lease:
                await lease.close()
            raise
        except Exception as exc:
            if lease:
                await lease.close()
            raise AppError("retrieval_unavailable", "Document retrieval is unavailable. Please retry.", 503) from exc
        except BaseException:
            if lease:
                await lease.close()
            raise
        if retrieved_revision != revision:
            if lease:
                await lease.close()
            raise AppError(
                "corpus_changed",
                "Documents changed during request deduplication. Please retry with the current corpus.",
                409,
            )
        try:
            optimization = await run_in_threadpool(optimize_chunks, points, settings)
            settings = await priced_settings(db, access.id, settings)
            await ensure_current_access(db, access, revision)
            workspace, workspace_remaining = await lock_workspace_budget(db, access, revision)
            generation_budget = max(0.0, float(request_budget) - (embedding_cost or 0.0))
            # Check whether any evidence actually fits before routing or reserving generation.
            preview_tier = "large" if settings.large_model_context_tokens >= settings.small_model_context_tokens else "small"
            _, preview_sources, preview_tokens, _ = await run_in_threadpool(
                assemble_context, data.question, optimization.points, history, settings, preview_tier, optimization.metadata)
            if preview_sources:
                decision = route_model(
                    data.question, history, optimization.points, settings, generation_budget, workspace_remaining,
                    assembled_input_tokens=preview_tokens, resolved_question=retrieval_question,
                )
                messages, admitted_sources, prompt_tokens, context_metadata = await run_in_threadpool(
                    assemble_context, data.question, optimization.points, history, settings,
                    decision.tier, optimization.metadata,
                )
                decision, tier_changed = finalize_route(decision, prompt_tokens, settings)
                if tier_changed:
                    messages, admitted_sources, prompt_tokens, context_metadata = await run_in_threadpool(
                        assemble_context, data.question, optimization.points, history, settings,
                        decision.tier, optimization.metadata,
                    )
                    decision, _ = finalize_route(decision, prompt_tokens, settings)
            else:
                admitted_sources = []
                context_metadata = optimization.metadata
                prompt_tokens = 0
            context_metadata["retrieval"] = retrieval_metadata
            if admitted_sources:
                await tracker.reserve(decision.estimated_cost_usd)
                tracker.generation_started = time.perf_counter()
                provider_result = await request.app.state.llm.complete(messages, decision)
                generation_latency_ms = round((time.perf_counter() - tracker.generation_started) * 1000)
                completion = provider_result.response
                # Normal response handling only; no answer grading or verification.
                answer = completion.choices[0].message.content if completion.choices else None
                if not isinstance(answer, str) or not answer.strip():
                    raise AppError("empty_model_response", "The language model returned no text. Please retry.", 502)
                await ensure_current_access(db, access, revision, lock=True)
                sources = [source.model_dump(mode="json") for source in admitted_sources]
                configured_model = provider_result.configured_model
                provider_model = getattr(completion, "model", None)
                model = provider_model if isinstance(provider_model, str) and len(provider_model) <= 255 else configured_model
                usage = getattr(completion, "usage", None)
                successful_input = getattr(usage, "prompt_tokens", None) or prompt_tokens
                successful_output = getattr(usage, "completion_tokens", None) or settings.llm_max_tokens
                successful_cost = model_cost(settings, provider_result.tier, successful_input, successful_output)
                failed_cost = sum(
                    model_cost(settings, attempt["tier"], prompt_tokens, settings.llm_max_tokens)
                    for attempt in provider_result.attempts if attempt["outcome"] != "success"
                )
                actual_cost = round(successful_cost + failed_cost, 8)
                provider_reported = [attempt.get("provider_cost") for attempt in provider_result.attempts
                                     if attempt.get("provider_cost") is not None]
                if provider_reported:
                    actual_cost = round(sum(float(value) for value in provider_reported) + failed_cost, 8)
                    cost_source = "actual" if len(provider_reported) == len(provider_result.attempts) else "estimated"
                else:
                    cost_source = "estimated"
                for attempt in provider_result.attempts:
                    if attempt.get("provider_cost") is not None:
                        attempt["cost_amount"] = float(attempt["provider_cost"])
                        attempt["cost_source"] = "actual"
                    else:
                        attempt["cost_amount"] = model_cost(settings, attempt["tier"],
                            attempt.get("input_tokens") or prompt_tokens,
                            attempt.get("output_tokens") or settings.llm_max_tokens)
                        attempt["cost_source"] = "estimated"
                await tracker.provider_calls(provider_result.attempts, provider_result.fallback_reason)
                total_cost = actual_cost + (embedding_cost or 0.0)
                total_cost_source = ("unknown" if embedding_calls and embedding_cost is None
                                     else "estimated" if embedding_cost is not None else cost_source)
                await tracker.reconcile(total_cost, total_cost_source)
                usage_metadata = {"generation": {
                    "configured_model": configured_model, "provider_model": provider_model,
                    "estimated_prompt_tokens": prompt_tokens,
                    "prompt_tokens": getattr(usage, "prompt_tokens", None),
                    "completion_tokens": getattr(usage, "completion_tokens", None),
                    "total_tokens": getattr(usage, "total_tokens", None),
                    "finish_reason": completion.choices[0].finish_reason,
                    "provider_attempts": provider_result.attempts,
                }, "request": {"llm_calls": len(provider_result.attempts), "embedding_calls": embedding_calls}}
                routing_metadata = decision.as_metadata()
                routing_metadata.update({
                    "executed_tier": provider_result.tier,
                    "executed_model": configured_model,
                    "provider_model": provider_model,
                    "fallback_reason": provider_result.fallback_reason,
                    "actual_request_cost_usd": total_cost,
                    "request_budget_usd": float(request_budget),
                    "request_budget_remaining_after_usd": max(0.0, float(request_budget) - total_cost),
                    "workspace_budget_usd": float(workspace.monthly_budget_usd),
                    "cost_source": total_cost_source,
                })
                context_metadata.update(citation_metadata(answer, admitted_sources))
            else:
                answer = "I couldn't find sufficient evidence in the selected documents to answer this question. Try a more specific question or upload relevant documents."
                sources = []
                model = "none"
                prompt_tokens = 0
                generation_latency_ms = 0
                context_metadata.update({"selected_chunks": 0, "input_tokens": 0, "insufficient_evidence": True})
                await tracker.reconcile(embedding_cost or 0.0, "estimated" if embedding_cost is not None else "unknown")
                usage_metadata = {"generation": {"finish_reason": "insufficient_evidence", "prompt_tokens": 0,
                                  "completion_tokens": 0, "provider_attempts": []},
                                  "request": {"llm_calls": 0, "embedding_calls": embedding_calls}}
                routing_metadata = {"selected_model": "none", "executed_model": "none",
                                    "reason": "No usable evidence; generation skipped", "estimated_request_cost_usd": 0,
                                    "request_budget_usd": float(request_budget),
                                    "actual_request_cost_usd": embedding_cost or 0.0,
                                    "cost_source": "estimated" if embedding_cost is not None else "unknown"}
            status = "miss"
            cache_metadata = {}
            deduplication_metadata = {
                "status": singleflight_outcome.status,
                "singleflight_used": singleflight_outcome.status == "leader",
                "fingerprint": singleflight_fingerprint,
                "waited_ms": singleflight_outcome.waited_ms,
            }
        except AppError as exc:
            attempts = getattr(exc, "provider_attempts", None)
            if attempts:
                failed_cost = 0.0
                for attempt in attempts:
                    attempt["cost_amount"] = model_cost(settings, attempt["tier"], prompt_tokens, settings.llm_max_tokens)
                    attempt["cost_source"] = "estimated"
                    failed_cost += attempt["cost_amount"]
                await tracker.provider_calls(attempts, getattr(exc, "fallback_reason", None))
                await tracker.reconcile(failed_cost + (embedding_cost or 0.0), "estimated", exc.code)
            if lease:
                await lease.close()
            raise
        except BaseException:
            if lease:
                await lease.close()
            raise

    usage_metadata.setdefault("request", {}).update({
        "cache_latency_ms": cache_latency_ms,
        "retrieval_latency_ms": locals().get("retrieval_latency_ms"),
        "generation_latency_ms": locals().get("generation_latency_ms"),
        "total_latency_ms": tracker.elapsed_ms(),
    })
    try:
        await ensure_current_access(db, access, revision, lock=True, cache_generation=generation)
        conversation = await conversation_for(db, access, user, conversation_id, lock=True)
        existing = await db.scalar(select(ConversationTurn).where(
            ConversationTurn.workspace_id == access.id, ConversationTurn.conversation_id == conversation.id,
            ConversationTurn.request_id == data.request_id))
        if existing:
            if lease:
                await lease.close()
            await db.commit()
            return existing
        conversation.turn_count += 1
        conversation.updated_at = datetime.now(timezone.utc)
        turn = ConversationTurn(workspace_id=access.id, conversation_id=conversation.id, request_id=data.request_id,
            sequence=conversation.turn_count, question=data.question, answer=answer, sources=sources, document_ids=document_ids,
            corpus_revision=revision, model=model, prompt_tokens=prompt_tokens, cache_status=status,
            cache_metadata=cache_metadata, usage_metadata=usage_metadata, routing_metadata=routing_metadata,
            context_metadata=context_metadata, deduplication_metadata=deduplication_metadata)
        db.add(turn)
        await db.commit()
    except BaseException:
        if lease:
            await lease.close()
        raise
    if lease:
        try:
            shared = SharedGeneration(
                eligibility=scope.eligibility, corpus_revision=revision, cache_generation=generation,
                answer=answer, sources=sources, model=model, prompt_tokens=prompt_tokens,
                usage_metadata=usage_metadata, routing_metadata=routing_metadata,
                context_metadata=context_metadata,
            )
            await lease.publish(shared.model_dump(mode="json"))
        finally:
            await lease.close()
    # Cache writes follow successful durable completion. Hits are not recached:
    # they never extend expiry or create semantic chains with drifting answers.
    if (status == "miss" and usage_metadata.get("generation", {}).get("finish_reason") == "stop"
            and context_metadata.get("citation_labels_valid", True)):
        try:
            record_to_store = cache.prepare_record(scope, embedding, turn)
            await cache.store(scope, record_to_store)
        except Exception:
            cache.report_unavailable()  # Optional cache failures cannot undo a committed answer.
    generation = usage_metadata.get("generation", {})
    request_usage = usage_metadata.get("request", {})
    accounted_cost = (routing_metadata.get("actual_request_cost_usd", 0)
                      if deduplication_metadata.get("status") not in ("cache_hit", "shared")
                      else (embedding_cost or 0.0))
    accounted_source = (routing_metadata.get("cost_source", "estimated")
                        if deduplication_metadata.get("status") not in ("cache_hit", "shared")
                        else ("estimated" if embedding_cost is not None else "unknown"))
    await tracker.finish(turn_id=turn.id, cache_status=status,
        deduplication_status=deduplication_metadata.get("status", "not_used"), model=model,
        routing_reason=routing_metadata.get("reason"), input_tokens=generation.get("prompt_tokens"),
        output_tokens=generation.get("completion_tokens"), embedding_tokens=embedding_tokens if embedding_calls else None,
        embedding_calls=request_usage.get("embedding_calls", 0),
        cache_latency_ms=cache_latency_ms,
        retrieval_latency_ms=locals().get("retrieval_latency_ms"),
        generation_latency_ms=locals().get("generation_latency_ms"),
        cost_amount=Decimal(str(accounted_cost)), cost_source=accounted_source,
        error_status=None)
    return turn
