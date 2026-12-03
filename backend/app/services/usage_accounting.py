from datetime import datetime, timezone
from decimal import Decimal
from time import perf_counter
from uuid import UUID, uuid4

from sqlalchemy import select

from app.core.errors import AppError
from app.db.models import Workspace
from app.db.usage import ProviderCall, UsageRequest


MONEY = Decimal("0.00000001")


class UsageTracker:
    def __init__(self, session_factory, workspace_id: UUID, user_id: UUID,
                 conversation_id: UUID, request_id: UUID):
        self.session_factory = session_factory
        self.workspace_id = workspace_id
        self.id = uuid4()
        self.started = perf_counter()
        self.cache_started = self.started
        self.retrieval_started = None
        self.generation_started = None
        self.user_id = user_id
        self.conversation_id = conversation_id
        self.request_id = request_id
        self.completed = False
        self.reconciled = False
        self.accrued_cost: float | None = None
        self.accrued_source = "unknown"

    async def create(self):
        async with self.session_factory() as db:
            db.add(UsageRequest(id=self.id, workspace_id=self.workspace_id, user_id=self.user_id,
                conversation_id=self.conversation_id, request_id=self.request_id))
            await db.commit()

    async def patch(self, **values):
        async with self.session_factory() as db:
            row = await db.scalar(select(UsageRequest).where(
                UsageRequest.id == self.id, UsageRequest.workspace_id == self.workspace_id).with_for_update())
            if row is None:
                return
            for key, value in values.items():
                setattr(row, key, value)
            await db.commit()

    async def reserve(self, amount: float):
        reserve = Decimal(str(amount)).quantize(MONEY)
        async with self.session_factory() as db:
            workspace = await db.scalar(select(Workspace).where(Workspace.id == self.workspace_id).with_for_update())
            row = await db.scalar(select(UsageRequest).where(
                UsageRequest.id == self.id, UsageRequest.workspace_id == self.workspace_id).with_for_update())
            if workspace is None or row is None:
                raise AppError("accounting_unavailable", "Request accounting is unavailable.", 503)
            now = datetime.now(timezone.utc)
            period = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            if workspace.budget_period_start < period:
                workspace.budget_period_start = period
                workspace.budget_spent_usd = Decimal("0")
                workspace.budget_reserved_usd = Decimal("0")
            available = workspace.monthly_budget_usd - workspace.budget_spent_usd - workspace.budget_reserved_usd
            if reserve > available:
                raise AppError("budget_exceeded", "The request no longer fits the remaining workspace budget.", 402)
            workspace.budget_reserved_usd += reserve
            row.reserved_amount += reserve
            await db.commit()

    async def reconcile(self, amount: float | None, source: str, error_status: str | None = None):
        if self.reconciled:
            return
        charge = Decimal(str(amount)).quantize(MONEY) if amount is not None else Decimal("0")
        async with self.session_factory() as db:
            workspace = await db.scalar(select(Workspace).where(Workspace.id == self.workspace_id).with_for_update())
            row = await db.scalar(select(UsageRequest).where(
                UsageRequest.id == self.id, UsageRequest.workspace_id == self.workspace_id).with_for_update())
            if workspace is None or row is None:
                return
            reserved = row.reserved_amount
            workspace.budget_reserved_usd = max(Decimal("0"), workspace.budget_reserved_usd - reserved)
            # Provider failure estimates are real budget charges when an attempt may be billable.
            workspace.budget_spent_usd += charge
            row.reserved_amount = Decimal("0")
            row.cost_amount = charge if amount is not None else None
            row.cost_source = source
            row.error_status = error_status
            await db.commit()
        self.reconciled = True

    async def provider_calls(self, attempts: list[dict], fallback_reason: str | None = None):
        async with self.session_factory() as db:
            for index, attempt in enumerate(attempts, 1):
                db.add(ProviderCall(workspace_id=self.workspace_id, usage_request_id=self.id,
                    attempt=index, tier=attempt["tier"], model=attempt["model"], outcome=attempt["outcome"],
                    fallback_reason=fallback_reason if index == len(attempts) else None,
                    input_tokens=attempt.get("input_tokens"), output_tokens=attempt.get("output_tokens"),
                    latency_ms=attempt.get("latency_ms"), cost_amount=attempt.get("cost_amount"),
                    cost_source=attempt.get("cost_source", "unknown")))
            await db.commit()

    def elapsed_ms(self):
        return round((perf_counter() - self.started) * 1000)

    async def finish(self, **values):
        values.update(total_latency_ms=self.elapsed_ms(), completed_at=datetime.now(timezone.utc))
        await self.patch(**values)
        self.completed = True
