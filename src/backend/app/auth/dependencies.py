from typing import Annotated

from fastapi import Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.queries import CurrentUser, get_user_by_session_token
from app.core.clock import Clock, get_clock
from app.core.db import get_session
from app.core.errors import AppError, ErrorCode

_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> CurrentUser:
    user = None
    if credentials is not None:
        user = await get_user_by_session_token(session, credentials.credentials, clock.now())
    if user is None:
        raise not_authenticated()
    return user


def not_authenticated() -> AppError:
    return AppError(
        ErrorCode.NOT_AUTHENTICATED,
        "Missing, expired, or revoked session token. Sign in again.",
        status.HTTP_401_UNAUTHORIZED,
        headers={"WWW-Authenticate": "Bearer"},
    )


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
