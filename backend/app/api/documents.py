from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Query, UploadFile
from sqlalchemy import func, select, update

from app.api.authorization import CurrentUser, Database, WorkspaceAccess
from app.api.document_schemas import DocumentDetail, DocumentList, DocumentOutput, DocumentStatus, VersionOutput
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.documents import Document, DocumentJob, DocumentVersion
from app.db.models import Workspace
from app.services.document_storage import storage_path, store_upload
from app.workers.documents import nudge_dispatcher

router = APIRouter(prefix="/workspaces/{workspace_id}/documents", tags=["Documents"])


async def get_document(db, access, document_id, *, lock=False, include_deleted=False):
    statement = select(Document).where(Document.workspace_id == access.id, Document.id == document_id)
    if not include_deleted:
        statement = statement.where(Document.deleted_at.is_(None))
    if lock:
        statement = statement.with_for_update()
    document = await db.scalar(statement.execution_options(populate_existing=True))
    if document is None:
        raise AppError("document_not_found", "Document not found.", 404)
    return document


async def latest_version(db, access, document):
    return await db.scalar(select(DocumentVersion).where(
        DocumentVersion.workspace_id == access.id, DocumentVersion.document_id == document.id,
        DocumentVersion.number == document.latest_version,
    ))


def output(document, version):
    return DocumentOutput(id=document.id, workspace_id=document.workspace_id,
        latest_version=document.latest_version, active_version=document.active_version,
        created_at=document.created_at, latest=VersionOutput.model_validate(version))


def make_version(access, document, stored):
    settings = get_settings()
    return DocumentVersion(id=uuid4(), workspace_id=access.id, document_id=document.id,
        number=document.latest_version, **stored, state="queued", chunk_count=0,
        chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap,
        embedding_model=settings.embedding_model, collection_name=settings.qdrant_collection)


@router.get("/limits")
async def upload_limits(access: WorkspaceAccess):
    return {"max_bytes": get_settings().upload_max_bytes, "extensions": ["pdf", "docx", "txt"]}


@router.post("", response_model=DocumentOutput, status_code=202)
async def upload_document(file: UploadFile, access: WorkspaceAccess, user: CurrentUser,
                          db: Database, background: BackgroundTasks):
    document = Document(id=uuid4(), workspace_id=access.id, latest_version=1)
    stored = await store_upload(file, access.id, document.id)
    try:
        db.add(document)
        await db.flush()
        version = make_version(access, document, stored)
        db.add(version)
        await db.flush()
        db.add(DocumentJob(workspace_id=access.id, document_id=document.id, version_id=version.id,
                           requested_by=user.id, kind="ingest", state="queued"))
        await db.commit()
    except BaseException:
        await db.rollback()
        storage_path(stored["storage_key"]).unlink(missing_ok=True)
        raise
    background.add_task(nudge_dispatcher)
    return output(document, version)


@router.get("", response_model=DocumentList)
async def list_documents(access: WorkspaceAccess, db: Database,
                         offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200)):
    rows = (await db.execute(select(Document, DocumentVersion).join(DocumentVersion,
        (DocumentVersion.document_id == Document.id) & (DocumentVersion.number == Document.latest_version),
    ).where(Document.workspace_id == access.id, DocumentVersion.workspace_id == access.id,
            Document.deleted_at.is_(None)).order_by(Document.created_at.desc(), Document.id)
        .offset(offset).limit(limit))).all()
    total = await db.scalar(select(func.count()).select_from(Document).where(
        Document.workspace_id == access.id, Document.deleted_at.is_(None)))
    revision = await db.scalar(select(Workspace.corpus_revision).where(Workspace.id == access.id))
    return DocumentList(items=[output(doc, version) for doc, version in rows], corpus_revision=revision, total=total)


@router.get("/{document_id}", response_model=DocumentDetail)
async def document_detail(document_id: UUID, access: WorkspaceAccess, db: Database):
    document = await get_document(db, access, document_id)
    versions = (await db.scalars(select(DocumentVersion).where(
        DocumentVersion.document_id == document.id, DocumentVersion.workspace_id == access.id,
    ).order_by(DocumentVersion.number.desc()))).all()
    return DocumentDetail(**output(document, versions[0]).model_dump(),
                          versions=[VersionOutput.model_validate(version) for version in versions])


@router.get("/{document_id}/status", response_model=DocumentStatus)
async def processing_status(document_id: UUID, access: WorkspaceAccess, db: Database):
    document = await get_document(db, access, document_id, include_deleted=True)
    version = await latest_version(db, access, document)
    cleanup = await db.scalar(select(DocumentJob).where(DocumentJob.workspace_id == access.id,
        DocumentJob.document_id == document.id, DocumentJob.kind == "cleanup"))
    return DocumentStatus(id=document.id, state=version.state, message=cleanup.message if cleanup else version.message,
        latest_version=document.latest_version, active_version=document.active_version,
        corpus_revision=await db.scalar(select(Workspace.corpus_revision).where(Workspace.id == access.id)),
        deleted=document.deleted_at is not None, cleanup_state=cleanup.state if cleanup else None)


@router.put("/{document_id}", response_model=DocumentOutput, status_code=202)
async def replace_document(document_id: UUID, file: UploadFile, access: WorkspaceAccess, user: CurrentUser,
                           db: Database, background: BackgroundTasks):
    document = await get_document(db, access, document_id, lock=True)
    previous = await latest_version(db, access, document)
    if previous.state in ("queued", "processing"):
        await file.close()
        raise AppError("document_busy", "Wait for the current ingestion to finish before replacing the document.", 409)
    stored = await store_upload(file, access.id, document.id)
    try:
        document.latest_version += 1
        version = make_version(access, document, stored)
        db.add(version)
        await db.flush()
        db.add(DocumentJob(workspace_id=access.id, document_id=document.id, version_id=version.id,
                           requested_by=user.id, kind="ingest", state="queued"))
        await db.commit()
    except BaseException:
        await db.rollback()
        storage_path(stored["storage_key"]).unlink(missing_ok=True)
        raise
    background.add_task(nudge_dispatcher)
    return output(document, version)


@router.post("/{document_id}/retry", response_model=DocumentOutput, status_code=202)
async def retry_document(document_id: UUID, access: WorkspaceAccess, user: CurrentUser,
                         db: Database, background: BackgroundTasks):
    document = await get_document(db, access, document_id, lock=True)
    version = await latest_version(db, access, document)
    if version.state != "failed":
        raise AppError("document_not_failed", "Only failed ingestion can be retried.", 409)
    job = await db.scalar(select(DocumentJob).where(DocumentJob.workspace_id == access.id,
        DocumentJob.document_id == document.id, DocumentJob.version_id == version.id, DocumentJob.kind == "ingest"))
    job.state = "queued"
    job.attempts = 0
    job.requested_by = user.id
    job.message = None
    job.available_at = datetime.now(timezone.utc)
    version.state = "queued"
    version.message = None
    await db.commit()
    background.add_task(nudge_dispatcher)
    return output(document, version)


@router.delete("/{document_id}", status_code=202)
async def delete_document(document_id: UUID, access: WorkspaceAccess, user: CurrentUser,
                          db: Database, background: BackgroundTasks):
    document = await get_document(db, access, document_id, lock=True, include_deleted=True)
    if document.deleted_at is None:
        document.deleted_at = datetime.now(timezone.utc)
        if document.active_version is not None:
            document.active_version = None
            await db.execute(update(Workspace).where(Workspace.id == access.id).values(
                corpus_revision=Workspace.corpus_revision + 1))
        db.add(DocumentJob(workspace_id=access.id, document_id=document.id, requested_by=user.id,
                           kind="cleanup", state="queued"))
        await db.commit()
    background.add_task(nudge_dispatcher)
    return {"id": document.id, "message": "Document removed from search. File and vector cleanup is queued.",
            "status_url": f"/api/v1/workspaces/{access.id}/documents/{document.id}/status"}
