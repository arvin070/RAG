from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.scoping import WorkspaceScopedMixin


class ModelPrice(WorkspaceScopedMixin, Base):
    __tablename__ = "model_prices"
    __table_args__ = (UniqueConstraint("workspace_id", "model", "effective_date"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    model: Mapped[str] = mapped_column(String(255))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    input_per_million: Mapped[Decimal] = mapped_column(Numeric(16, 8))
    output_per_million: Mapped[Decimal] = mapped_column(Numeric(16, 8))
    embedding_per_million: Mapped[Decimal | None] = mapped_column(Numeric(16, 8), nullable=True)
    effective_date: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UsageRequest(WorkspaceScopedMixin, Base):
    __tablename__ = "usage_requests"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    request_id: Mapped[UUID] = mapped_column()
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    turn_id: Mapped[UUID | None] = mapped_column(ForeignKey("conversation_turns.id", ondelete="SET NULL"), nullable=True)
    cache_status: Mapped[str] = mapped_column(String(16), default="pending")
    deduplication_status: Mapped[str] = mapped_column(String(24), default="pending")
    model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    routing_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_calls: Mapped[int] = mapped_column(Integer, default=0)
    cache_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retrieval_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    generation_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_amount: Mapped[Decimal | None] = mapped_column(Numeric(16, 8), nullable=True)
    cost_currency: Mapped[str] = mapped_column(String(3), default="USD")
    cost_source: Mapped[str] = mapped_column(String(16), default="unknown")
    reserved_amount: Mapped[Decimal] = mapped_column(Numeric(16, 8), default=Decimal("0"))
    error_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProviderCall(WorkspaceScopedMixin, Base):
    __tablename__ = "provider_calls"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    usage_request_id: Mapped[UUID] = mapped_column(ForeignKey("usage_requests.id", ondelete="CASCADE"), index=True)
    attempt: Mapped[int] = mapped_column(Integer)
    tier: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(255))
    outcome: Mapped[str] = mapped_column(String(32))
    fallback_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_amount: Mapped[Decimal | None] = mapped_column(Numeric(16, 8), nullable=True)
    cost_source: Mapped[str] = mapped_column(String(16), default="unknown")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
