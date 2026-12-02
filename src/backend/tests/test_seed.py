from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.security import verify_password
from app.seed import DEMO_USERS, seed_users


async def test_seed_creates_demo_users_once_and_keeps_existing_ones(
    db_session: AsyncSession,
) -> None:
    assert await seed_users(db_session) == len(DEMO_USERS)
    assert await seed_users(db_session) == 0

    users = (await db_session.scalars(select(User))).all()
    assert sorted(user.username for user in users) == sorted(u for u, _, _ in DEMO_USERS)
    for user in users:
        password = next(p for u, _, p in DEMO_USERS if u == user.username)
        assert user.password_hash != password
        assert verify_password(password, user.password_hash)
