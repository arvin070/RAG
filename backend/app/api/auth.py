from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.api.authorization import AuthenticatedSession, CurrentUser, Database, get_authenticated_session
from app.api.schemas import LoginInput, RegisterInput, TokenOutput, UserOutput
from app.core.errors import AppError
from app.core.security import dummy_hash, issue_session, password_hasher
from app.db.models import AuthSession, User

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register", response_model=TokenOutput, status_code=201)
async def register(data: RegisterInput, db: Database, response: Response):
    password_hash = await run_in_threadpool(password_hasher.hash, data.password.get_secret_value())
    user = User(email=str(data.email), name=data.name, password_hash=password_hash)
    db.add(user)
    try:
        await db.flush()
        token, expires_at = await issue_session(db, user)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise AppError("email_unavailable", "An account with this email already exists.", 409) from exc
    response.headers["Cache-Control"] = "no-store"
    return TokenOutput(access_token=token, expires_at=expires_at, user=UserOutput.model_validate(user))


@router.post("/login", response_model=TokenOutput)
async def login(data: LoginInput, db: Database, response: Response):
    user = await db.scalar(select(User).where(User.email == str(data.email)))
    stored_hash = user.password_hash if user else await run_in_threadpool(dummy_hash)
    valid, updated_hash = await run_in_threadpool(
        password_hasher.verify_and_update, data.password.get_secret_value(), stored_hash,
    )
    if not valid or user is None:
        raise AppError("invalid_credentials", "Email or password is incorrect.", 401)
    if updated_hash:
        user.password_hash = updated_hash
    await db.execute(delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.expires_at <= func.now()))
    token, expires_at = await issue_session(db, user)
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    return TokenOutput(access_token=token, expires_at=expires_at, user=UserOutput.model_validate(user))


@router.get("/me", response_model=UserOutput)
async def current_user(user: CurrentUser, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return user


@router.post("/logout", status_code=204)
async def logout(db: Database, auth: Annotated[AuthenticatedSession, Depends(get_authenticated_session)]):
    await db.delete(auth.session)
    await db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
