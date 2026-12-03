from datetime import date, datetime, time, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError

from app.api.authorization import Database, WorkspaceAccess, WorkspaceOwner
from app.db.usage import ModelPrice, ProviderCall, UsageRequest
from app.core.errors import AppError

router = APIRouter(prefix="/workspaces/{workspace_id}/analytics", tags=["Usage analytics"])


class PriceInput(BaseModel):
    model: str = Field(min_length=1, max_length=255)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    input_per_million: Decimal = Field(ge=0, max_digits=16, decimal_places=8)
    output_per_million: Decimal = Field(ge=0, max_digits=16, decimal_places=8)
    embedding_per_million: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=8)
    effective_date: date

    @field_validator("currency")
    @classmethod
    def currency_code(cls, value):
        if not value.isalpha():
            raise ValueError("Currency must be a three-letter code")
        return value.upper()


class PriceOutput(PriceInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID


@router.get("/prices", response_model=list[PriceOutput])
async def prices(access: WorkspaceAccess, db: Database):
    return list((await db.scalars(select(ModelPrice).where(ModelPrice.workspace_id == access.id)
        .order_by(ModelPrice.model, ModelPrice.effective_date.desc()))).all())


@router.post("/prices", response_model=PriceOutput, status_code=201)
async def create_price(data: PriceInput, access: WorkspaceOwner, db: Database):
    row = ModelPrice(workspace_id=access.id, **data.model_dump())
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise AppError("price_exists", "A price already exists for this model and effective date.", 409) from exc
    return row


@router.delete("/prices/{price_id}", status_code=204)
async def delete_price(price_id: UUID, access: WorkspaceOwner, db: Database):
    row = await db.scalar(select(ModelPrice).where(ModelPrice.id == price_id, ModelPrice.workspace_id == access.id))
    if row is not None:
        await db.delete(row)
        await db.commit()
    return Response(status_code=204)


def range_start(value: date):
    return datetime.combine(value, time.min, tzinfo=timezone.utc)


@router.get("/summary")
async def summary(access: WorkspaceAccess, db: Database,
                  start: date | None = Query(default=None), end: date | None = Query(default=None)):
    query = select(
        func.count(UsageRequest.id).label("requests"),
        func.coalesce(func.sum(UsageRequest.input_tokens), 0).label("input_tokens"),
        func.coalesce(func.sum(UsageRequest.output_tokens), 0).label("output_tokens"),
        func.coalesce(func.sum(UsageRequest.embedding_tokens), 0).label("embedding_tokens"),
        func.coalesce(func.sum(UsageRequest.cost_amount), 0).label("cost"),
        func.count(UsageRequest.id).filter(UsageRequest.cache_status.in_(("exact_hit", "semantic_hit"))).label("hits"),
        func.avg(UsageRequest.total_latency_ms).label("average_latency_ms"),
    ).where(UsageRequest.workspace_id == access.id)
    if start:
        query = query.where(UsageRequest.started_at >= range_start(start))
    if end:
        query = query.where(UsageRequest.started_at < range_start(end))
    row = (await db.execute(query)).one()
    requests = int(row.requests)
    return {"requests": requests, "input_tokens": int(row.input_tokens), "output_tokens": int(row.output_tokens),
            "embedding_tokens": int(row.embedding_tokens), "cost": float(row.cost), "currency": "USD",
            "cache_hits": int(row.hits), "cache_hit_rate": (int(row.hits) / requests if requests else 0),
            "average_latency_ms": round(float(row.average_latency_ms or 0), 2)}


@router.get("/models")
async def models(access: WorkspaceAccess, db: Database):
    rows = (await db.execute(select(UsageRequest.model, func.count(), func.coalesce(func.sum(UsageRequest.cost_amount), 0))
        .where(UsageRequest.workspace_id == access.id, UsageRequest.model.is_not(None))
        .group_by(UsageRequest.model).order_by(func.count().desc()))).all()
    return {"items": [{"model": model, "requests": count, "cost": float(cost), "currency": "USD"}
                      for model, count, cost in rows]}


@router.get("/latency")
async def latency(access: WorkspaceAccess, db: Database):
    row = (await db.execute(select(func.avg(UsageRequest.cache_latency_ms), func.avg(UsageRequest.retrieval_latency_ms),
        func.avg(UsageRequest.generation_latency_ms), func.avg(UsageRequest.total_latency_ms))
        .where(UsageRequest.workspace_id == access.id))).one()
    return {"cache_ms": float(row[0] or 0), "retrieval_ms": float(row[1] or 0),
            "generation_ms": float(row[2] or 0), "total_ms": float(row[3] or 0)}


@router.get("/daily")
async def daily(access: WorkspaceAccess, db: Database, days: int = Query(default=30, ge=1, le=366)):
    day = func.date_trunc("day", UsageRequest.started_at)
    rows = (await db.execute(select(day, func.count(), func.coalesce(func.sum(UsageRequest.cost_amount), 0),
        func.count().filter(UsageRequest.cache_status.in_(("exact_hit", "semantic_hit"))),
        func.avg(UsageRequest.total_latency_ms)).where(UsageRequest.workspace_id == access.id)
        .group_by(day).order_by(day.desc()).limit(days))).all()
    return {"items": [{"date": value.date(), "requests": count, "cost": float(cost), "currency": "USD",
                       "cache_hits": hits, "average_latency_ms": float(latency or 0)}
                      for value, count, cost, hits, latency in reversed(rows)]}


@router.get("/provider-calls")
async def provider_calls(access: WorkspaceAccess, db: Database, limit: int = Query(default=100, ge=1, le=500)):
    rows = (await db.scalars(select(ProviderCall).where(ProviderCall.workspace_id == access.id)
                             .order_by(ProviderCall.created_at.desc()).limit(limit))).all()
    return {"items": [{"attempt": row.attempt, "tier": row.tier, "model": row.model,
                       "outcome": row.outcome, "fallback_reason": row.fallback_reason,
                       "input_tokens": row.input_tokens, "output_tokens": row.output_tokens,
                       "latency_ms": row.latency_ms, "cost": float(row.cost_amount) if row.cost_amount is not None else None,
                       "cost_source": row.cost_source, "created_at": row.created_at} for row in rows]}
