from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.auth import service
from app.auth.dependencies import CurrentUserDep
from app.auth.schemas import LoginRequest, LoginResponse, RegisterRequest, UserOut
from app.core.clock import ClockDep
from app.core.config import Settings, get_settings
from app.core.db import SessionDep
from app.core.errors import ErrorResponse

router = APIRouter(prefix="/auth", tags=["auth"])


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
    return _login_response(result)


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
async def register(
    body: RegisterRequest,
    session: SessionDep,
    clock: ClockDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> LoginResponse:
    result = await service.register(
        session,
        username=body.username,
        password=body.password,
        clock=clock,
        session_ttl=timedelta(hours=settings.session_ttl_hours),
    )
    return _login_response(result)


def _login_response(result: service.LoginResult) -> LoginResponse:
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
