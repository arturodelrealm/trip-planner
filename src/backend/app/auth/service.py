import asyncio
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthSession, User
from app.auth.security import (
    dummy_password_hash,
    hash_password,
    hash_session_token,
    new_session_token,
    normalize_username,
    verify_password,
)
from app.core.clock import Clock
from app.core.errors import AppError, ErrorCode


@dataclass(frozen=True)
class LoginResult:
    user: User
    token: str
    expires_at: datetime


def _invalid_credentials() -> AppError:
    # Same error for unknown user and wrong password: the response must not reveal
    # which usernames exist.
    return AppError(
        ErrorCode.INVALID_CREDENTIALS,
        "Invalid username or password.",
        status.HTTP_401_UNAUTHORIZED,
    )


async def login(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    clock: Clock,
    session_ttl: timedelta,
) -> LoginResult:
    user = await session.scalar(select(User).where(User.username == normalize_username(username)))
    # Argon2 is CPU-bound; run it off the event loop so other requests keep flowing.
    password_hash = user.password_hash if user else dummy_password_hash()
    password_ok = await asyncio.to_thread(verify_password, password, password_hash)
    if user is None or not password_ok:
        raise _invalid_credentials()

    return await _start_session(session, user=user, clock=clock, session_ttl=session_ttl)


async def register(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    clock: Clock,
    session_ttl: timedelta,
) -> LoginResult:
    normalized = normalize_username(username)
    password_hash = await asyncio.to_thread(hash_password, password)
    user = User(username=normalized, display_name=normalized, password_hash=password_hash)
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        # The unique constraint also catches two registrations racing for one name.
        await session.rollback()
        raise AppError(
            ErrorCode.USERNAME_TAKEN,
            "That username is already taken.",
            status.HTTP_409_CONFLICT,
        ) from None
    return await _start_session(session, user=user, clock=clock, session_ttl=session_ttl)


async def _start_session(
    session: AsyncSession, *, user: User, clock: Clock, session_ttl: timedelta
) -> LoginResult:
    token = new_session_token()
    now = clock.now()
    auth_session = AuthSession(
        user_id=user.id,
        token_hash=hash_session_token(token),
        created_at=now,
        expires_at=now + session_ttl,
    )
    session.add(auth_session)
    await session.commit()
    return LoginResult(user=user, token=token, expires_at=auth_session.expires_at)


async def logout(session: AsyncSession, *, session_id: uuid.UUID, clock: Clock) -> None:
    await session.execute(
        update(AuthSession)
        .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=clock.now())
    )
    await session.commit()
