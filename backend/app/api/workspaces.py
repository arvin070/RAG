from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.authorization import CurrentUser, Database, WorkspaceAccess, WorkspaceOwner
from app.api.schemas import (EmailInput, MemberOutput, WorkspaceBudgetInput, WorkspaceBudgetOutput,
                             WorkspaceInput, WorkspaceOutput, WorkspaceSettingsInput, WorkspaceSettingsOutput)
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.models import User, Workspace, WorkspaceMembership
from app.services.workspace_settings import get_or_create_workspace_settings

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])


def refresh_budget_period(workspace: Workspace) -> None:
    period_start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if workspace.budget_period_start < period_start:
        workspace.budget_period_start = period_start
        workspace.budget_spent_usd = Decimal("0")
        workspace.budget_reserved_usd = Decimal("0")


def budget_output(workspace: Workspace) -> WorkspaceBudgetOutput:
    return WorkspaceBudgetOutput(
        monthly_budget_usd=workspace.monthly_budget_usd,
        spent_usd=workspace.budget_spent_usd,
        reserved_usd=workspace.budget_reserved_usd,
        remaining_usd=max(Decimal("0"), workspace.monthly_budget_usd - workspace.budget_spent_usd
                          - workspace.budget_reserved_usd),
        period_start=workspace.budget_period_start,
    )


def workspace_output(workspace: Workspace, role: str) -> WorkspaceOutput:
    return WorkspaceOutput(id=workspace.id, name=workspace.name, role=role, corpus_revision=workspace.corpus_revision)


@router.get("", response_model=list[WorkspaceOutput])
async def list_workspaces(user: CurrentUser, db: Database):
    rows = (await db.execute(select(Workspace, WorkspaceMembership.role).join(
        WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id,
    ).where(WorkspaceMembership.user_id == user.id).order_by(Workspace.created_at, Workspace.id))).all()
    return [workspace_output(workspace, role) for workspace, role in rows]


@router.post("", response_model=WorkspaceOutput, status_code=201)
async def create_workspace(data: WorkspaceInput, user: CurrentUser, db: Database):
    workspace = Workspace(name=data.name, monthly_budget_usd=get_settings().workspace_monthly_budget_usd)
    db.add(workspace)
    await db.flush()
    await get_or_create_workspace_settings(db, workspace.id, get_settings())
    db.add(WorkspaceMembership(workspace_id=workspace.id, user_id=user.id, role="owner"))
    await db.commit()
    return workspace_output(workspace, "owner")


@router.get("/{workspace_id}", response_model=WorkspaceOutput)
async def get_workspace(access: WorkspaceAccess):
    return workspace_output(access.workspace, access.membership.role)


@router.get("/{workspace_id}/budget", response_model=WorkspaceBudgetOutput)
async def get_workspace_budget(access: WorkspaceAccess, db: Database):
    workspace = await db.scalar(select(Workspace).where(Workspace.id == access.id).with_for_update()
                                .execution_options(populate_existing=True))
    refresh_budget_period(workspace)
    await db.commit()
    return budget_output(workspace)


@router.patch("/{workspace_id}/budget", response_model=WorkspaceBudgetOutput)
async def update_workspace_budget(data: WorkspaceBudgetInput, access: WorkspaceOwner, db: Database):
    workspace = await db.scalar(select(Workspace).where(Workspace.id == access.id).with_for_update()
                                .execution_options(populate_existing=True))
    refresh_budget_period(workspace)
    committed = workspace.budget_spent_usd + workspace.budget_reserved_usd
    if data.monthly_budget_usd < committed:
        raise AppError("budget_below_committed", "The budget cannot be lower than settled spend plus active reservations.", 409)
    workspace.monthly_budget_usd = data.monthly_budget_usd
    await db.commit()
    return budget_output(workspace)


@router.get("/{workspace_id}/settings", response_model=WorkspaceSettingsOutput)
async def get_workspace_runtime_settings(access: WorkspaceAccess, db: Database):
    row = await get_or_create_workspace_settings(db, access.id, get_settings())
    await db.commit()
    return row


@router.patch("/{workspace_id}/settings", response_model=WorkspaceSettingsOutput)
async def update_workspace_runtime_settings(data: WorkspaceSettingsInput, access: WorkspaceOwner, db: Database):
    environment = get_settings()
    if data.output_token_limit + 1024 >= min(environment.small_model_context_tokens,
                                             environment.large_model_context_tokens):
        raise AppError("output_limit_too_large", "The output limit does not leave enough room in the configured model context windows.", 422)
    workspace = await db.scalar(select(Workspace).where(Workspace.id == access.id).with_for_update())
    row = await get_or_create_workspace_settings(db, access.id, environment)
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    row.updated_at = datetime.now(timezone.utc)
    workspace.cache_generation += 1
    await db.commit()
    return row


@router.get("/{workspace_id}/members", response_model=list[MemberOutput])
async def list_members(access: WorkspaceAccess, db: Database):
    rows = (await db.execute(select(User, WorkspaceMembership.role).join(
        WorkspaceMembership, WorkspaceMembership.user_id == User.id,
    ).where(WorkspaceMembership.workspace_id == access.id).order_by(User.name, User.id))).all()
    return [MemberOutput(user_id=user.id, name=user.name, email=user.email, role=role) for user, role in rows]


@router.post("/{workspace_id}/members", response_model=MemberOutput, status_code=201)
async def add_member(data: EmailInput, access: WorkspaceOwner, db: Database):
    user = await db.scalar(select(User).where(User.email == str(data.email)))
    if user is None:
        raise AppError("user_not_found", "This user must register before being added.", 404)
    db.add(WorkspaceMembership(workspace_id=access.id, user_id=user.id, role="member"))
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise AppError("already_member", "This user already belongs to the workspace.", 409) from exc
    return MemberOutput(user_id=user.id, name=user.name, email=user.email, role="member")


@router.delete("/{workspace_id}/members/{user_id}", status_code=204)
async def remove_member(user_id: UUID, access: WorkspaceOwner, db: Database):
    membership = await db.get(WorkspaceMembership, (access.id, user_id))
    if membership is None:
        raise AppError("member_not_found", "Membership not found.", 404)
    if membership.role == "owner":
        raise AppError("owner_removal_forbidden", "The workspace owner cannot be removed.", 409)
    await db.delete(membership)
    await db.commit()
    return Response(status_code=204)
