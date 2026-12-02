"""Session factory. One ``AsyncSession`` per unit of work (request, job, script)."""

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: objects stay usable after commit (e.g. to build responses).
    return async_sessionmaker(engine, expire_on_commit=False)
