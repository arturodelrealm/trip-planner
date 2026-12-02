import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthSession, User
from app.auth.security import hash_session_token


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    username: str
    display_name: str
    session_id: uuid.UUID


async def get_user_by_session_token(
    session: AsyncSession, token: str, now: datetime
) -> CurrentUser | None:
    row = (
        await session.execute(
            select(AuthSession.id, User.id, User.username, User.display_name)
            .join(User, User.id == AuthSession.user_id)
            .where(
                AuthSession.token_hash == hash_session_token(token),
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            )
        )
    ).one_or_none()
    if row is None:
        return None
    session_id, user_id, username, display_name = row
    return CurrentUser(
        id=user_id, username=username, display_name=display_name, session_id=session_id
    )
