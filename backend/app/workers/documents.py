import asyncio
import hashlib
import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from uuid import UUID, uuid5

from qdrant_client import AsyncQdrantClient, models
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.db.documents import Document, DocumentJob, DocumentVersion
from app.db.models import Workspace, WorkspaceMembership
from app.services.document_storage import remove_document_files, storage_path
from app.services.document_vectors import remove_vectors
from app.services.embeddings import EmbeddingService
from app.services.retrieval_policy import sparse_text
from app.services.extraction import IngestionError, chunk_sections, extract
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def embeddings():
    return EmbeddingService(get_settings())


def new_engine():
    return create_async_engine(get_settings().database_url.get_secret_value(), poolclass=NullPool)


def new_vectors():
    settings = get_settings()
    return AsyncQdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key.get_secret_value() or None,
                             timeout=60, check_compatibility=False)


async def dispatch():
    engine = new_engine()
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            jobs = (await db.scalars(select(DocumentJob).where(
                DocumentJob.state.in_(["queued", "processing"]), DocumentJob.available_at <= func.now(),
            ).order_by(DocumentJob.available_at).limit(100).with_for_update(skip_locked=True))).all()
            for job in jobs:
                # Publish before commit: a crash may duplicate work, never silently lose it.
                await asyncio.to_thread(run_document_job.apply_async, args=[str(job.id)], retry=False)
                job.available_at = datetime.now(timezone.utc) + timedelta(seconds=60)
            await db.commit()
    finally:
        await engine.dispose()


@celery_app.task(name="documents.dispatch")
def dispatch_document_jobs():
    asyncio.run(dispatch())


def nudge_dispatcher():
    try:
        dispatch_document_jobs.apply_async(retry=False)
    except Exception:
        # Celery beat will deliver the committed outbox after the broker recovers.
        logger.warning("document_dispatch_delayed", extra={"event": "document_dispatch_delayed"})


async def scoped_document(db, workspace_id, document_id, lock=False):
    statement = select(Document).where(Document.id == document_id, Document.workspace_id == workspace_id)
    if lock:
        statement = statement.with_for_update()
    return await db.scalar(statement.execution_options(populate_existing=True))


async def member_exists(db, job):
    return await db.scalar(select(WorkspaceMembership.user_id).where(
        WorkspaceMembership.workspace_id == job.workspace_id, WorkspaceMembership.user_id == job.requested_by,
    )) is not None


async def ingest(db, client, job, document):
    version = await db.scalar(select(DocumentVersion).where(
        DocumentVersion.id == job.version_id, DocumentVersion.workspace_id == job.workspace_id,
        DocumentVersion.document_id == document.id,
    ))
    if version is None:
        job.state = "done"
        await db.commit()
        return
    if document.deleted_at is not None or document.latest_version != version.number:
        job.state = "done"
        await db.commit()
        return
    if document.active_version == version.number and version.state == "ready":
        job.state = "done"
        await db.commit()
        return
    if not await member_exists(db, job):
        raise IngestionError("Processing stopped because the uploader no longer belongs to this workspace.")
    if version.embedding_model != get_settings().embedding_model:
        raise IngestionError("The embedding model configuration changed. Replace this document to reindex it.")
    version.state = "processing"
    version.message = "Extracting text, creating chunks, and indexing embeddings."
    await db.commit()
    sections, warning = await asyncio.to_thread(extract, storage_path(version.storage_key), version.file_type)
    chunks = chunk_sections(sections, version.chunk_size, version.chunk_overlap)
    # Remove any partial attempt. This version has not yet been published.
    await remove_vectors(client, version.collection_name, job.workspace_id, document.id, version.id)
    batch_size = get_settings().embedding_batch_size
    collection_ready = False
    for start in range(0, len(chunks), batch_size):
        document = await scoped_document(db, job.workspace_id, document.id)
        if document.deleted_at is not None or document.latest_version != version.number:
            await remove_vectors(client, version.collection_name, job.workspace_id, document.id, version.id)
            job.state = "done"
            await db.commit()
            return
        if not await member_exists(db, job):
            raise IngestionError("Processing stopped because the uploader no longer belongs to this workspace.")
        await db.commit()
        batch = chunks[start:start + batch_size]
        vectors = await embeddings().encode([chunk["text"] for chunk in batch])
        if not collection_ready:
            if not await client.collection_exists(version.collection_name):
                try:
                    await client.create_collection(version.collection_name,
                        vectors_config=models.VectorParams(size=len(vectors[0]), distance=models.Distance.COSINE))
                except Exception:
                    if not await client.collection_exists(version.collection_name):
                        raise
            info = await client.get_collection(version.collection_name)
            params = info.config.params.vectors
            if (not isinstance(params, models.VectorParams) or params.size != len(vectors[0])
                    or params.distance != models.Distance.COSINE):
                raise IngestionError("Embedding dimensions or distance do not match the Qdrant collection. Configure a new collection and reindex.")
            lexical_collection = version.collection_name + "_lexical_v2"
            if not await client.collection_exists(lexical_collection):
                try:
                    await client.create_collection(lexical_collection, vectors_config={},
                        sparse_vectors_config={"lexical": models.SparseVectorParams()})
                except Exception:
                    if not await client.collection_exists(lexical_collection):
                        raise
            collection_ready = True
        points = [models.PointStruct(
            id=str(uuid5(version.id, str(chunk["chunk_index"]))), vector=vector,
            payload={**chunk, "workspace_id": str(job.workspace_id), "document_id": str(document.id),
                     "version": version.number, "version_id": str(version.id), "filename": version.filename,
                     "ingestion_config_version": get_settings().ingestion_config_version, "sha256": version.sha256, "embedding_model": version.embedding_model},
        ) for chunk, vector in zip(batch, vectors, strict=True)]
        await client.upsert(version.collection_name, points=points, wait=True)
        lexical_points = [models.PointStruct(id=point.id,
            vector={"lexical": sparse_text(point.payload["text"])}, payload=point.payload) for point in points]
        await client.upsert(version.collection_name + "_lexical_v2", points=lexical_points, wait=True)
    # Atomic publication in PostgreSQL, after all upserts have completed.
    document = await scoped_document(db, job.workspace_id, document.id, lock=True)
    if document.deleted_at is not None or document.latest_version != version.number:
        job.state = "done"
        await db.commit()
        await remove_vectors(client, version.collection_name, job.workspace_id, document.id, version.id)
        return
    if not await member_exists(db, job):
        raise IngestionError("Processing stopped because the uploader no longer belongs to this workspace.")
    document.active_version = version.number
    version.state = "ready"
    version.message = warning
    version.chunk_count = len(chunks)
    job.state = "done"
    job.message = None
    await db.execute(update(Workspace).where(Workspace.id == job.workspace_id).values(
        corpus_revision=Workspace.corpus_revision + 1,
    ))
    await db.commit()


async def cleanup(db, client, job, document):
    # Deletion was authorized before the durable tombstone was committed. Cleanup
    # must finish even if the requesting member subsequently loses membership.
    if document.deleted_at is None:
        job.state = "done"
        await db.commit()
        return
    collections = (await db.scalars(select(DocumentVersion.collection_name).where(
        DocumentVersion.workspace_id == job.workspace_id, DocumentVersion.document_id == document.id,
    ).distinct())).all()
    for collection in collections:
        await remove_vectors(client, collection, job.workspace_id, document.id)
    await asyncio.to_thread(remove_document_files, job.workspace_id, document.id)
    job.state = "done"
    job.message = None
    await db.commit()


async def process(job_id):
    engine = new_engine()
    client = new_vectors()
    try:
        # Dedicated connection owns the advisory lock across transaction commits.
        async with engine.connect() as connection:
            async with AsyncSession(bind=connection, expire_on_commit=False) as db:
                job = await db.get(DocumentJob, UUID(job_id))
                if job is None or job.state not in ("queued", "processing"):
                    return
                lock_key = int.from_bytes(hashlib.sha256(f"{job.workspace_id}:{job.document_id}".encode()).digest()[:8], "big", signed=True)
                locked = await db.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key})
                if not locked:
                    return
                try:
                    await db.refresh(job)
                    if job.state not in ("queued", "processing"):
                        return
                    document = await scoped_document(db, job.workspace_id, job.document_id)
                    if document is None:
                        return
                    if job.kind == "ingest" and job.state == "processing" and job.attempts >= 3:
                        job.state = "failed"
                        job.message = "Worker stopped repeatedly during processing. Retry ingestion or replace the file."
                        version = await db.scalar(select(DocumentVersion).where(
                            DocumentVersion.id == job.version_id, DocumentVersion.workspace_id == job.workspace_id,
                        ))
                        if version and version.state != "ready":
                            version.state = "failed"
                            version.message = job.message
                        await db.commit()
                        return
                    job.state = "processing"
                    job.attempts += 1
                    await db.commit()
                    try:
                        if job.kind == "cleanup":
                            await cleanup(db, client, job, document)
                        else:
                            await ingest(db, client, job, document)
                    except Exception as exc:
                        await db.rollback()
                        job = await db.get(DocumentJob, UUID(job_id), populate_existing=True)
                        safe_message = str(exc) if isinstance(exc, IngestionError) else "Processing service unavailable. Retrying automatically; if it persists, retry from the document page."
                        retry = job.kind == "cleanup" or (not isinstance(exc, IngestionError) and job.attempts < 3)
                        job.state = "queued" if retry else "failed"
                        job.message = safe_message
                        job.available_at = datetime.now(timezone.utc) + timedelta(seconds=min(300, 30 * job.attempts))
                        if job.version_id:
                            version = await db.scalar(select(DocumentVersion).where(
                                DocumentVersion.id == job.version_id, DocumentVersion.workspace_id == job.workspace_id,
                            ))
                            if version and version.state != "ready":
                                version.state = "queued" if retry else "failed"
                                version.message = safe_message if retry or isinstance(exc, IngestionError) else "Processing failed after repeated service errors. Retry ingestion or replace the file."
                        await db.commit()
                        logger.error("document_job_failed", extra={"event": "document_job_failed", "error_type": type(exc).__name__})
                finally:
                    await db.rollback()
                    await db.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
                    await db.commit()
    finally:
        await client.close()
        await engine.dispose()


@celery_app.task(name="documents.run", acks_late=True, reject_on_worker_lost=True,
                 soft_time_limit=1740, time_limit=1800)
def run_document_job(job_id: str):
    asyncio.run(process(job_id))
