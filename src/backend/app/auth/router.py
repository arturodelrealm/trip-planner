from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service
from app.auth.dependencies import CurrentUserDep
from app.auth.schemas import LoginRequest, LoginResponse, UserOut
from app.core.clock import Clock, get_clock
from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.errors import ErrorResponse

router = APIRouter(prefix="/auth", tags=["auth"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
ClockDep = Annotated[Clock, Depends(get_clock)]


@router.post(
    "/login",
    responses={401: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
async def login(
    body: LoginRequest,
    session: SessionDep,
    clock: ClockDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> LoginResponse:
    result = await service.login(
        session,
        username=body.username,
        password=body.password,
        clock=clock,
        session_ttl=timedelta(hours=settings.session_ttl_hours),
    )
    return LoginResponse(
        access_token=result.token,
        expires_at=result.expires_at,
        user=UserOut(
            id=result.user.id,
            username=result.user.username,
            display_name=result.user.display_name,
        ),
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={401: {"model": ErrorResponse}},
)
async def logout(current_user: CurrentUserDep, session: SessionDep, clock: ClockDep) -> Response:
    await service.logout(session, session_id=current_user.session_id, clock=clock)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", responses={401: {"model": ErrorResponse}})
async def me(current_user: CurrentUserDep) -> UserOut:
    return UserOut(
        id=current_user.id,
        username=current_user.username,
        display_name=current_user.display_name,
    )
