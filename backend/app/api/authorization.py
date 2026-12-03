from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import hash_token
from app.db.models import AuthSession, User, Workspace, WorkspaceMembership
from app.db.session import get_session

Database = Annotated[AsyncSession, Depends(get_session)]
bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthenticatedSession:
    user: User
    session: AuthSession


async def get_authenticated_session(
    db: Database,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AuthenticatedSession:
    unauthorized = HTTPException(401, "Your session is invalid or expired. Please sign in.",
                                 headers={"WWW-Authenticate": "Bearer"})
    if credentials is None or len(credentials.credentials) > 256:
        raise unauthorized
    result = (await db.execute(
        select(AuthSession, User).join(User, User.id == AuthSession.user_id).where(
            AuthSession.token_hash == hash_token(credentials.credentials),
            AuthSession.expires_at > func.now(),
        )
    )).first()
    if result is None:
        raise unauthorized
    return AuthenticatedSession(user=result[1], session=result[0])


async def get_current_user(auth: Annotated[AuthenticatedSession, Depends(get_authenticated_session)]) -> User:
    return auth.user


CurrentUser = Annotated[User, Depends(get_current_user)]


@dataclass(frozen=True)
class AuthorizedWorkspace:
    workspace: Workspace
    membership: WorkspaceMembership

    @property
    def id(self) -> UUID:
        return self.workspace.id

    def cache_key(self, namespace: str, key: str) -> str:
        return f"workspace:{self.id}:{namespace}:{key}"


async def require_workspace(workspace_id: UUID, user: CurrentUser, db: Database) -> AuthorizedWorkspace:
    result = (await db.execute(
        select(Workspace, WorkspaceMembership).join(
            WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id,
        ).where(Workspace.id == workspace_id, WorkspaceMembership.user_id == user.id)
    )).first()
    if result is None:
        # Same response for an unknown workspace or a non-member; no existence leak.
        raise AppError("workspace_not_found", "Workspace not found or access unavailable.", 404)
    return AuthorizedWorkspace(workspace=result[0], membership=result[1])


WorkspaceAccess = Annotated[AuthorizedWorkspace, Depends(require_workspace)]


async def require_workspace_owner(access: WorkspaceAccess) -> AuthorizedWorkspace:
    if access.membership.role != "owner":
        raise AppError("owner_required", "Only the workspace owner can manage membership.", 403)
    return access


WorkspaceOwner = Annotated[AuthorizedWorkspace, Depends(require_workspace_owner)]
