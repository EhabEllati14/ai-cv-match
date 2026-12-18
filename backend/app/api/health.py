"""Health endpoints (spec 05 §2).

* `/health/live`: the process is up; never touches dependencies.
* `/health/ready`: database, file storage, LibreOffice binary and LLM model availability.
  The model check calls the provider, so its result is cached for 5 minutes. The answer names
  failing checks only, never connection strings, keys or exception messages (LLM-07/08).
"""

import shutil
import time
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text

from app.api.deps import ContainerDep
from app.core.container import Container
from app.core.logging import get_logger

router = APIRouter(prefix="/health", tags=["health"])
log = get_logger(__name__)

MODEL_CHECK_TTL_S = 300.0
Check = Literal["database", "storage", "libreoffice", "llm_model"]


class LiveResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadyResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[Check, bool]
    failing: list[Check]


@router.get("/live", response_model=LiveResponse)
async def live() -> LiveResponse:
    """Process is up. Never touches dependencies, so it stays cheap and always answers."""
    return LiveResponse()


@router.get("/ready", response_model=ReadyResponse, responses={503: {"model": ReadyResponse}})
async def ready(container: ContainerDep) -> JSONResponse:
    checks: dict[Check, bool] = {
        "database": await _database(container),
        "storage": await _storage(container),
        "libreoffice": shutil.which(container.settings.libreoffice_path) is not None,
        "llm_model": await _models(container),
    }
    failing = [name for name, ok in checks.items() if not ok]
    body = ReadyResponse(status="unavailable" if failing else "ok", checks=checks, failing=failing)
    if failing:
        log.warning("not_ready", failing=failing)
    return JSONResponse(body.model_dump(), status_code=503 if failing else 200)


async def _database(container: Container) -> bool:
    try:
        async with container.db() as db:
            await db.execute(text("select 1"))
    except Exception:  # any failure means "not ready"; the reason goes to logs, not to the client
        log.warning("ready_check_failed", check="database", exc_info=True)
        return False
    return True


async def _storage(container: Container) -> bool:
    try:
        return await container.store.ping()
    except Exception:
        log.warning("ready_check_failed", check="storage", exc_info=True)
        return False


async def _models(container: Container) -> bool:
    if container.llm is None:
        return False
    cached = container.extras.get("model_check")
    now = time.monotonic()
    if cached is not None and now - cached[0] < MODEL_CHECK_TTL_S:
        return bool(cached[1])
    try:
        ok = await container.llm.provider.check_models()
    except Exception:
        log.warning("ready_check_failed", check="llm_model", exc_info=True)
        ok = False
    container.extras["model_check"] = (now, ok)
    return ok
