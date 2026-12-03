import asyncio
import time
from uuid import UUID
from app.services.retrieval_policy import sparse_text, fuse_and_rerank

from qdrant_client import AsyncQdrantClient, models
from sqlalchemy import select

from app.api.authorization import AuthorizedWorkspace
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.documents import Document, DocumentVersion
from app.db.models import Workspace, WorkspaceMembership


def document_filter(workspace_id, document_id, version_id=None):
    conditions = [models.FieldCondition(key="workspace_id", match=models.MatchValue(value=str(workspace_id))),
                  models.FieldCondition(key="document_id", match=models.MatchValue(value=str(document_id)))]
    if version_id is not None:
        conditions.append(models.FieldCondition(key="version_id", match=models.MatchValue(value=str(version_id))))
    return models.Filter(must=conditions)


async def remove_vectors(client, collection, workspace_id, document_id, version_id=None):
    for name in (collection, collection + "_lexical_v2"):
        if await client.collection_exists(name):
            await client.delete(collection_name=name,
                                points_selector=models.FilterSelector(filter=document_filter(workspace_id, document_id, version_id)),
                                wait=True)


async def search_active_chunks(db, client: AsyncQdrantClient, access: AuthorizedWorkspace,
                               vector: list[float], limit: int = 10,
                               document_ids: list[UUID] | None = None, score_threshold: float | None = None,
                               query_text: str | None = None, settings=None, metadata=None):
    """Only authorized, active ready versions; never return a staged version."""
    settings = settings or get_settings()
    metadata = metadata if metadata is not None else {}
    for _ in range(3):
        revision = await db.scalar(select(Workspace.corpus_revision).where(Workspace.id == access.id))
        statement = select(DocumentVersion).join(Document, Document.id == DocumentVersion.document_id).where(
            Document.workspace_id == access.id, DocumentVersion.workspace_id == access.id,
            Document.deleted_at.is_(None), DocumentVersion.number == Document.active_version,
            DocumentVersion.state == "ready")
        if document_ids is not None:
            statement = statement.where(Document.id.in_(document_ids))
        versions = (await db.scalars(statement)).all()
        if document_ids is not None and {version.document_id for version in versions} != set(document_ids):
            raise AppError("documents_unavailable", "One or more selected documents are unavailable or have no ready version.", 409)
        if any(version.embedding_model != get_settings().embedding_model for version in versions):
            raise AppError("embedding_configuration_changed", "Reindex documents using the configured embedding model.", 409)
        if versions and {version.collection_name for version in versions} != {get_settings().qdrant_collection}:
            raise AppError("index_configuration_changed", "Reindex documents using the configured collection.", 409)
        conditions = [models.FieldCondition(key="workspace_id", match=models.MatchValue(value=str(access.id))),
                      models.FieldCondition(key="version_id", match=models.MatchAny(any=[str(version.id) for version in versions]))]
        if document_ids is not None:
            conditions.append(models.FieldCondition(key="document_id", match=models.MatchAny(any=[str(value) for value in document_ids])))
        points = []
        if versions:
            result = await client.query_points(collection_name=get_settings().qdrant_collection, query=vector, limit=max(limit, settings.retrieval_candidates),
                query_filter=models.Filter(must=conditions), with_payload=True, score_threshold=score_threshold)
            lexical = []
            optional_started = time.perf_counter()
            metadata.update({"hybrid_status": "disabled", "reranker": "candidate_bm25" if settings.retrieval_rerank_enabled else "disabled",
                             "retrieval_compute_cost_usd": None, "additional_provider_calls": 0})
            if settings.retrieval_hybrid_enabled and query_text:
                try:
                    async with asyncio.timeout(settings.retrieval_optional_timeout_seconds):
                        sparse = sparse_text(query_text)
                        if sparse.indices:
                            lexical_result = await client.query_points(
                                collection_name=settings.qdrant_collection + "_lexical_v2", query=sparse, using="lexical",
                                query_filter=models.Filter(must=conditions), with_payload=True,
                                limit=max(limit, settings.retrieval_candidates))
                            lexical = lexical_result.points
                    metadata["hybrid_status"] = "used" if lexical else "no_keyword_candidates"
                except Exception:
                    metadata["hybrid_status"] = "dense_fallback"
            candidates = fuse_and_rerank(result.points, lexical, query_text or "", settings)
            metadata.update({"optional_retrieval_ms": round((time.perf_counter()-optional_started)*1000),
                             "dense_candidates": len(result.points), "keyword_candidates": len(lexical)})
            by_id = {str(version.id): version for version in versions}
            for point in candidates:
                payload = point.payload or {}
                version = by_id.get(payload.get("version_id"))
                if version is None or payload.get("workspace_id") != str(access.id) or payload.get("document_id") != str(version.document_id):
                    raise AppError("invalid_index_metadata", "Document index metadata is inconsistent. Reindex the document.", 503)
                # Canonical names/version numbers come from the indexed version's database row.
                point.payload = {**payload, "filename": version.filename, "version": version.number}
                points.append(point)
        current_revision = await db.scalar(select(Workspace.corpus_revision).where(Workspace.id == access.id))
        membership = await db.get(WorkspaceMembership, (access.id, access.membership.user_id), populate_existing=True)
        if membership is None:
            raise AppError("workspace_not_found", "Workspace access is no longer available.", 404)
        if revision == current_revision:
            return points[:limit], revision
    raise AppError("corpus_changing", "Workspace documents changed during retrieval. Please retry.", 409)
