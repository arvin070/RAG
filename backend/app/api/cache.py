from fastapi import APIRouter, Request
from sqlalchemy import select, update

from app.api.authorization import Database, WorkspaceOwner
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.models import Workspace, WorkspaceMembership
from app.services.answer_cache import AnswerCache

router = APIRouter(prefix="/workspaces/{workspace_id}/cache", tags=["Answer cache"])


@router.delete("")
async def clear_workspace_cache(access: WorkspaceOwner, db: Database, request: Request):
    # Hold membership while committing invalidation so a concurrent revocation
    # cannot authorize a later clear. The generation is durable even if Redis fails.
    member = (await db.execute(select(WorkspaceMembership.role, WorkspaceMembership.created_at).where(
        WorkspaceMembership.workspace_id == access.id, WorkspaceMembership.user_id == access.membership.user_id,
    ).with_for_update(read=True))).first()
    if member is None or member.role != "owner" or member.created_at != access.membership.created_at:
        raise AppError("owner_required", "Only the workspace owner can clear the cache.", 403)
    generation = await db.scalar(update(Workspace).where(Workspace.id == access.id).values(
        cache_generation=Workspace.cache_generation + 1).returning(Workspace.cache_generation))
    await db.commit()
    cache = AnswerCache(request.app.state.redis, request.app.state.qdrant, get_settings(), access)
    complete = await cache.clear_retired(generation)
    return {"generation": generation, "invalidated": True, "cleanup_complete": complete,
            "message": "Workspace cache cleared. Previously cached entries are no longer eligible.",
            "cleanup_note": "Retired records expire automatically; stale vectors are also pruned on subsequent cache writes."}
