from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class VersionOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    number: int
    filename: str
    file_type: str
    size_bytes: int
    sha256: str
    state: Literal["queued", "processing", "ready", "failed"]
    message: str | None
    chunk_count: int
    chunk_size: int
    chunk_overlap: int
    embedding_model: str
    created_at: datetime


class DocumentOutput(BaseModel):
    id: UUID
    workspace_id: UUID
    latest_version: int
    active_version: int | None
    created_at: datetime
    latest: VersionOutput


class DocumentDetail(DocumentOutput):
    versions: list[VersionOutput]


class DocumentList(BaseModel):
    items: list[DocumentOutput]
    corpus_revision: int
    total: int


class DocumentStatus(BaseModel):
    id: UUID
    state: str
    message: str | None
    latest_version: int
    active_version: int | None
    corpus_revision: int
    deleted: bool
    cleanup_state: str | None = None
