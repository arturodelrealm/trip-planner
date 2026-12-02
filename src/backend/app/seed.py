"""Idempotent demo data. Run with `python -m app.seed`.

Demo credentials are documented in the README; they are local test identities,
not secrets.
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.security import hash_password
from app.core.config import Settings
from app.core.db import create_engine, create_sessionmaker

DEMO_USERS = (
    ("organizer", "Olivia Organizer", "organizer-demo"),
    ("editor", "Eddie Editor", "editor-demo"),
    ("viewer", "Vera Viewer", "viewer-demo"),
    ("outsider", "Oscar Outsider", "outsider-demo"),
)


async def seed_users(session: AsyncSession) -> int:
    """Creates missing demo users and returns how many were created. Existing users,
    including their passwords, are left untouched."""
    existing = set((await session.scalars(select(User.username))).all())
    created = 0
    for username, display_name, password in DEMO_USERS:
        if username in existing:
            continue
        session.add(
            User(
                username=username, display_name=display_name, password_hash=hash_password(password)
            )
        )
        created += 1
    await session.commit()
    return created


async def _main() -> None:
    engine = create_engine(Settings().database_url)
    try:
        async with create_sessionmaker(engine)() as session:
            created = await seed_users(session)
        print(f"Seed complete: {created} demo user(s) created.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
