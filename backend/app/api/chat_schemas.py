from datetime import datetime
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator


class ConversationInput(BaseModel):
    title: str = Field(default="New conversation", min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def trim_title(cls, value):
        if not value.strip():
            raise ValueError("Title must not be blank")
        return value.strip()


class ConversationOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    workspace_id: UUID
    title: str
    turn_count: int
    created_at: datetime
    updated_at: datetime


class QuestionInput(BaseModel):
    request_id: UUID
    question: str = Field(min_length=1, max_length=8000)
    document_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=100)
    max_cost_usd: float | None = Field(default=None, gt=0, le=100)

    @field_validator("question")
    @classmethod
    def trim_question(cls, value):
        if not value.strip():
            raise ValueError("Question must not be blank")
        return value.strip()

    @field_validator("document_ids")
    @classmethod
    def unique_documents(cls, value):
        return sorted(set(value), key=str) if value is not None else None


class SourceOutput(BaseModel):
    label: str
    chunk_id: str
    document_id: UUID
    version_id: UUID
    version: int
    filename: str
    page: int | None
    section: str | None
    excerpt: str
    score: float


class TurnOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    request_id: UUID
    sequence: int
    question: str
    answer: str
    sources: list[SourceOutput]
    document_ids: list[UUID] | None
    corpus_revision: int
    model: str
    prompt_tokens: int
    cache_status: Literal["exact_hit", "semantic_hit", "miss"] = "miss"
    cache_metadata: dict = Field(default_factory=dict)
    usage_metadata: dict = Field(default_factory=dict)
    routing_metadata: dict = Field(default_factory=dict)
    context_metadata: dict = Field(default_factory=dict)
    deduplication_metadata: dict = Field(default_factory=dict)
    created_at: datetime

    @computed_field
    @property
    def selected_model(self) -> str:
        return self.routing_metadata.get("selected_model") or self.model

    @computed_field
    @property
    def routing_reason(self) -> str:
        return self.routing_metadata.get("reason", "Legacy turn without routing metadata.")

    @computed_field
    @property
    def estimated_request_cost_usd(self) -> float:
        return float(self.routing_metadata.get("estimated_request_cost_usd", 0))

    @computed_field
    @property
    def deduplication_status(self) -> str:
        return self.deduplication_metadata.get("status", "not_used")

    @computed_field
    @property
    def context_size_tokens(self) -> int:
        return int(self.context_metadata.get("input_tokens", 0))


class ConversationDetail(ConversationOutput):
    turns: list[TurnOutput]
    has_more: bool


class ConversationList(BaseModel):
    items: list[ConversationOutput]
    total: int
