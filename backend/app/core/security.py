import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from pwdlib import PasswordHash
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import AuthSession, User

password_hasher = PasswordHash.recommended()


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    return password_hasher.hash(secrets.token_urlsafe(32))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def issue_session(session: AsyncSession, user: User) -> tuple[str, datetime]:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=get_settings().auth_token_ttl_minutes)
    session.add(AuthSession(token_hash=hash_token(token), user_id=user.id, expires_at=expires_at))
    return token, expires_at
