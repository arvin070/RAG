import asyncio
import hashlib
import json
import logging
import math
import time
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from qdrant_client import models
from sqlalchemy import select

from app.api.chat_schemas import SourceOutput
from app.core.errors import AppError
from app.db.documents import Document, DocumentVersion
from app.services.chat_context import SYSTEM_PROMPT
from app.services.retrieval_policy import VERSION, semantic_equivalence

logger = logging.getLogger(__name__)


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class CacheScope:
    metadata: dict
    eligibility: str
    exact_hash: str
    query: str

    @property
    def generation(self):
        return self.metadata["generation"]


class CacheRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    schema_version: Literal[1] = 1
    id: UUID
    metadata: dict
    eligibility: str
    exact_hash: str
    query: str
    query_embedding: list[float] = Field(min_length=1)
    answer: str = Field(min_length=1)
    sources: list[SourceOutput] = Field(min_length=1)
    original_model: str
    prompt_tokens: int
    usage_metadata: dict
    routing_metadata: dict = Field(default_factory=dict)
    context_metadata: dict = Field(default_factory=dict)
    created_at: float
    expires_at: float


@dataclass(frozen=True)
class CacheHit:
    record: CacheRecord
    status: str
    similarity: float | None = None


def build_scope(access, revision, generation, document_ids, history, question, settings, request_budget_usd):
    # Fingerprint all loaded candidate history, a conservative superset of the
    # token-bounded prompt history. Extra context causes a miss, never unsafe reuse.
    context = [{"question": turn.question, "answer": turn.answer, "sources": turn.sources,
                "document_ids": turn.document_ids, "corpus_revision": turn.corpus_revision} for turn in history]
    config = {
        "assembly_version": 2, "retrieval_policy": VERSION,
        "retrieval_settings": {key: value for key, value in settings.model_dump().items()
                               if key.startswith("retrieval_") or key in ("ingestion_config_version", "chunk_token_limit")}, "system_prompt": SYSTEM_PROMPT,
        "prompt_version": settings.prompt_config_version,
        "embedding_version": settings.embedding_config_version,
        "embedding_model": settings.embedding_model, "embedding_device": settings.embedding_device,
        "normalized_embeddings": True, "document_collection": settings.qdrant_collection,
        "context_tokens": settings.chat_context_token_limit, "history_tokens": settings.chat_history_token_limit,
        "history_turns": settings.chat_history_turns,
        "small_context_tokens": settings.small_model_context_tokens,
        "large_context_tokens": settings.large_model_context_tokens,
        "top_k": settings.chat_retrieval_top_k, "min_similarity": settings.chat_min_similarity,
        "chunk_size": settings.chunk_size, "chunk_overlap": settings.chunk_overlap,
        "context_max_chunks": settings.context_max_chunks,
        "context_overlap_threshold": settings.context_overlap_threshold,
        "context_shingle_words": settings.context_shingle_words,
        "context_document_repeat_penalty": settings.context_document_repeat_penalty,
        "small_model": settings.small_model, "large_model": settings.large_model,
        "small_api_base": settings.small_model_api_base, "large_api_base": settings.large_model_api_base,
        "router_version": settings.router_version,
        "router_thresholds": {
            "large_score": settings.router_large_score_threshold,
            "question_length": settings.router_question_length_threshold,
            "complexity_signals": settings.router_complexity_signal_threshold,
            "context_tokens": settings.router_context_token_threshold,
            "low_relevance": settings.router_low_relevance_threshold,
            "multi_document": settings.router_multi_document_minimum,
        },
        "model_prices": {
            "small_input": settings.small_model_input_cost_per_million,
            "small_output": settings.small_model_output_cost_per_million,
            "large_input": settings.large_model_input_cost_per_million,
            "large_output": settings.large_model_output_cost_per_million,
        },
        "provider_attempts": settings.provider_max_attempts,
        "large_to_small_fallback": settings.provider_large_to_small_fallback,
        "request_budget_usd": float(request_budget_usd),
        "max_output_tokens": settings.llm_max_tokens, "cache_ttl_seconds": settings.answer_cache_ttl_seconds,
    }
    metadata = {
        "schema_version": 1, "workspace_id": str(access.id), "user_id": str(access.membership.user_id),
        "access_scope": digest({"policy": "private-conversation-v1", "user": str(access.membership.user_id),
                                "joined": access.membership.created_at.isoformat(), "role": access.membership.role}),
        "document_ids": document_ids, "corpus_revision": revision, "generation": generation,
        "context_hash": digest(context), "config_hash": digest(config),
        "prompt_config_version": settings.prompt_config_version,
        "embedding_config_version": settings.embedding_config_version,
        "embedding_model": settings.embedding_model,
    }
    eligibility = digest(metadata)
    return CacheScope(metadata, eligibility, digest({"eligibility": eligibility, "query": question}), question)


async def active_versions(db, access, document_ids):
    statement = select(DocumentVersion).join(Document, Document.id == DocumentVersion.document_id).where(
        Document.workspace_id == access.id, DocumentVersion.workspace_id == access.id,
        Document.deleted_at.is_(None), Document.active_version == DocumentVersion.number, DocumentVersion.state == "ready")
    if document_ids is not None:
        statement = statement.where(Document.id.in_([UUID(value) for value in document_ids]))
    versions = (await db.scalars(statement)).all()
    if document_ids is not None and {str(version.document_id) for version in versions} != set(document_ids):
        raise AppError("documents_unavailable", "One or more selected documents are unavailable or have no ready version.", 409)
    return {str(version.id): version for version in versions}


def sources_available(record, versions):
    # Resource eligibility only. This does not evaluate the answer's correctness.
    for source in record.sources:
        version = versions.get(str(source.version_id))
        if (version is None or str(version.document_id) != str(source.document_id)
                or version.number != source.version or version.filename != source.filename):
            return False
    return True


class AnswerCache:
    def __init__(self, redis, vectors, settings, access):
        self.redis = redis
        self.vectors = vectors
        self.settings = settings
        self.access = access

    def key(self, generation, suffix):
        return self.access.cache_key("answer-cache", f"g{generation}:{suffix}")

    def report_unavailable(self):
        logger.warning("answer_cache_unavailable", extra={"event": "answer_cache_unavailable"})

    async def read_record(self, scope, entry_id, versions):
        # IDs from Redis/Qdrant never become arbitrary Redis key paths.
        entry_id = str(UUID(str(entry_id)))
        raw = await self.redis.get(self.key(scope.generation, f"record:{entry_id}"))
        if raw is None:
            return None
        record = CacheRecord.model_validate_json(raw)
        now = time.time()
        if (str(record.id) != entry_id or record.metadata != scope.metadata or record.eligibility != scope.eligibility
                or record.expires_at <= now or record.created_at > now or record.created_at >= record.expires_at
                or record.exact_hash != digest({"eligibility": record.eligibility, "query": record.query})
                or not sources_available(record, versions)):
            return None
        return record

    async def exact(self, scope, versions):
        if not self.settings.answer_cache_enabled:
            return None
        try:
            async with asyncio.timeout(self.settings.cache_operation_timeout_seconds):
                entry_id = await self.redis.get(self.key(scope.generation, f"exact:{scope.exact_hash}"))
                if not entry_id:
                    return None
                record = await self.read_record(scope, entry_id, versions)
                if record and record.query == scope.query and record.exact_hash == scope.exact_hash:
                    return CacheHit(record, "exact_hit")
        except Exception:
            self.report_unavailable()
        return None

    async def semantic(self, scope, embedding, versions):
        if not self.settings.answer_cache_enabled:
            return None
        try:
            async with asyncio.timeout(self.settings.cache_operation_timeout_seconds):
                if not await self.vectors.collection_exists(self.settings.answer_cache_collection):
                    return None
                result = await self.vectors.query_points(
                    collection_name=self.settings.answer_cache_collection, query=embedding,
                    query_filter=models.Filter(must=[
                        models.FieldCondition(key="workspace_id", match=models.MatchValue(value=str(self.access.id))),
                        models.FieldCondition(key="eligibility", match=models.MatchValue(value=scope.eligibility)),
                        models.FieldCondition(key="expires_at", range=models.Range(gt=time.time())),
                    ]), limit=self.settings.answer_cache_candidates,
                    score_threshold=self.settings.answer_cache_similarity_threshold, with_payload=True)
                for point in result.points:
                    try:
                        record = await self.read_record(scope, point.id, versions)
                    except (ValueError, ValidationError):
                        continue
                    if record and len(record.query_embedding) == len(embedding):
                        accepted, reason = semantic_equivalence(scope.query, record.query)
                        logger.info("semantic_cache_candidate", extra={"event": "semantic_cache_candidate", "cache_candidate_accepted": accepted, "cache_candidate_reason": reason})
                        if accepted:
                            return CacheHit(record, "semantic_hit", point.score)
        except Exception:
            self.report_unavailable()
        return None

    def prepare_record(self, scope, embedding, turn):
        if not self.settings.answer_cache_enabled or not turn.sources:
            return None
        now = time.time()
        return CacheRecord(id=uuid4(), metadata=scope.metadata, eligibility=scope.eligibility,
            exact_hash=scope.exact_hash, query=scope.query, query_embedding=embedding,
            answer=turn.answer, sources=turn.sources, original_model=turn.model, prompt_tokens=turn.prompt_tokens,
            usage_metadata=turn.usage_metadata, routing_metadata=turn.routing_metadata,
            context_metadata=turn.context_metadata,
            created_at=now, expires_at=now + self.settings.answer_cache_ttl_seconds)

    async def store(self, scope, record):
        if record is None:
            return False
        try:
            async with asyncio.timeout(self.settings.cache_operation_timeout_seconds):
                # Redis is authoritative. Record and pointer share one absolute deadline.
                deadline = math.floor(record.expires_at * 1000)
                async with self.redis.pipeline(transaction=True) as pipeline:
                    pipeline.set(self.key(scope.generation, f"record:{record.id}"), record.model_dump_json(), pxat=deadline)
                    pipeline.set(self.key(scope.generation, f"exact:{scope.exact_hash}"), str(record.id), pxat=deadline)
                    await pipeline.execute()
        except Exception:
            self.report_unavailable()
            return False
        try:
            async with asyncio.timeout(self.settings.cache_operation_timeout_seconds):
                collection = self.settings.answer_cache_collection
                if not await self.vectors.collection_exists(collection):
                    try:
                        await self.vectors.create_collection(collection,
                            vectors_config=models.VectorParams(size=len(record.query_embedding), distance=models.Distance.COSINE))
                    except Exception:
                        if not await self.vectors.collection_exists(collection):
                            raise
                info = await self.vectors.get_collection(collection)
                params = info.config.params.vectors
                if not isinstance(params, models.VectorParams) or params.size != len(record.query_embedding) or params.distance != models.Distance.COSINE:
                    self.report_unavailable()
                    return True  # Exact caching still works; use a new collection for new dimensions.
                await self.vectors.upsert(collection, points=[models.PointStruct(id=str(record.id), vector=record.query_embedding,
                    payload={**scope.metadata, "eligibility": scope.eligibility, "exact_hash": record.exact_hash,
                             "created_at": record.created_at, "expires_at": record.expires_at})], wait=True)
                # Qdrant does not expire vectors automatically. Reclaim stale vectors
                # opportunistically, always constrained to this authorized workspace.
                await self.vectors.delete(collection_name=collection, points_selector=models.FilterSelector(filter=models.Filter(
                    must=[models.FieldCondition(key="workspace_id", match=models.MatchValue(value=str(self.access.id)))],
                    should=[models.FieldCondition(key="expires_at", range=models.Range(lte=time.time())),
                            models.FieldCondition(key="generation", range=models.Range(lt=scope.generation)),
                            models.FieldCondition(key="corpus_revision", range=models.Range(lt=scope.metadata["corpus_revision"]))],
                )), wait=True)
        except Exception:
            self.report_unavailable()
        return True

    async def clear_retired(self, generation):
        complete = True
        try:
            async with asyncio.timeout(self.settings.cache_operation_timeout_seconds):
                prefix = self.access.cache_key("answer-cache", "")
                async for key in self.redis.scan_iter(match=f"{prefix}g*", count=200):
                    key = key.decode() if isinstance(key, bytes) else key
                    key_generation = key[len(prefix):].split(":", 1)[0]
                    if key_generation.startswith("g") and key_generation[1:].isdigit() and int(key_generation[1:]) < generation:
                        await self.redis.unlink(key)
        except Exception:
            self.report_unavailable()
            complete = False
        try:
            async with asyncio.timeout(self.settings.cache_operation_timeout_seconds):
                if await self.vectors.collection_exists(self.settings.answer_cache_collection):
                    await self.vectors.delete(collection_name=self.settings.answer_cache_collection,
                        points_selector=models.FilterSelector(filter=models.Filter(must=[
                            models.FieldCondition(key="workspace_id", match=models.MatchValue(value=str(self.access.id))),
                            models.FieldCondition(key="generation", range=models.Range(lt=generation)),
                        ])), wait=True)
        except Exception:
            self.report_unavailable()
            complete = False
        return complete
