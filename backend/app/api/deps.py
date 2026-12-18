"""FastAPI dependencies: container access, DB unit of work, current session, rate limits."""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.container import Container
from app.core.errors import SessionRequired
from app.core.ratelimit import DEFAULT_PER_SESSION, Limit
from app.db.models import SessionRow
from app.services import sessions

COOKIE_NAME = "cvm_session"


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


ContainerDep = Annotated[Container, Depends(get_container)]


async def get_db(container: ContainerDep) -> AsyncIterator[AsyncSession]:
    """One transaction per request: committed when the handler returns, rolled back on error."""
    async with container.db() as db, db.begin():
        yield db


# scope="function": the commit finishes BEFORE the response is sent. With the default ("request")
# FastAPI sends the response first, so a browser could use a new session cookie before the
# session row was committed and get SESSION_REQUIRED (race found by the real-AI E2E run, T23).
DbDep = Annotated[AsyncSession, Depends(get_db, scope="function")]


def client_ip(request: Request) -> str:
    # Behind Render/Vercel the platform sets X-Forwarded-For; uvicorn's --proxy-headers resolves it
    # into request.client when the proxy is trusted (configured at deploy time).
    return request.client.host if request.client else "unknown"


async def current_session(request: Request, db: DbDep, container: ContainerDep) -> SessionRow:
    s = container.settings
    row = await sessions.resolve(
        db,
        request.cookies.get(COOKIE_NAME),
        retention=timedelta(hours=s.data_retention_hours),
        max_age=timedelta(hours=s.session_max_hours),
    )
    if row is None:
        raise SessionRequired
    await container.rate_limiter.hit(f"s:{row.id}:default", DEFAULT_PER_SESSION)
    return row


SessionDep = Annotated[SessionRow, Depends(current_session)]


async def limit_session(container: Container, session: SessionRow, name: str, limit: Limit) -> None:
    await container.rate_limiter.hit(f"s:{session.id}:{name}", limit)


async def limit_ip(container: Container, request: Request, name: str, limit: Limit) -> None:
    await container.rate_limiter.hit(f"ip:{client_ip(request)}:{name}", limit)
