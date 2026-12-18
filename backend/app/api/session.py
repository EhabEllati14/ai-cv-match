"""`POST /session`, `DELETE /session` (spec 05 §2, FR-7)."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from app.api.deps import COOKIE_NAME, ContainerDep, DbDep, client_ip, limit_ip
from app.core.errors import SessionRequired
from app.core.ratelimit import SESSIONS_PER_IP
from app.services import sessions
from app.services.retention import purge_session

router = APIRouter(prefix="/session", tags=["session"])


class SessionResponse(BaseModel):
    expires_at: datetime


def _set_cookie(response: Response, token: str, max_age: int, secure: bool) -> None:
    response.set_cookie(
        COOKIE_NAME, token, max_age=max_age, path="/api", httponly=True, secure=secure, samesite="lax"
    )


@router.post("", response_model=SessionResponse)
async def create_or_refresh(
    request: Request, response: Response, db: DbDep, container: ContainerDep
) -> SessionResponse:
    s = container.settings
    retention = timedelta(hours=s.data_retention_hours)
    row = await sessions.resolve(
        db,
        request.cookies.get(COOKIE_NAME),
        retention=retention,
        max_age=timedelta(hours=s.session_max_hours),
    )
    if row is not None:
        return SessionResponse(expires_at=row.expires_at)
    await limit_ip(container, request, "session", SESSIONS_PER_IP)
    ip_hash = sessions.hash_ip(client_ip(request), s.session_secret.get_secret_value(), datetime.now(UTC))
    row, token = await sessions.create(db, retention=retention, ip_hash=ip_hash)
    _set_cookie(response, token, int(retention.total_seconds()), secure=s.is_production)
    return SessionResponse(expires_at=row.expires_at)


@router.delete("", status_code=204)
async def delete_my_data(request: Request, container: ContainerDep) -> Response:
    s = container.settings
    async with container.db() as db:
        row = await sessions.resolve(
            db,
            request.cookies.get(COOKIE_NAME),
            retention=timedelta(hours=s.data_retention_hours),
            max_age=timedelta(hours=s.session_max_hours),
        )
        await db.commit()
    if row is None:
        raise SessionRequired
    await purge_session(container.db, container.store, row.id, container.delete_threads)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE_NAME, path="/api", httponly=True, secure=s.is_production, samesite="lax")
    return response
