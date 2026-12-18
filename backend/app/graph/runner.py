"""In-process job runner (spec 02 §3.4): bounded concurrency behind a small `JobQueue` interface.

The interface is all the API and the graphs see, so a real queue can replace this class later
without touching nodes. Runs are fire-and-forget tasks; state lives in Postgres and the
LangGraph checkpointer, so a restart loses nothing (runs are resumed at startup).
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Literal, Protocol

from app.core.logging import get_logger

log = get_logger(__name__)

RunKind = Literal["analysis", "generation"]
Handler = Callable[[uuid.UUID], Awaitable[None]]


class JobQueue(Protocol):
    async def enqueue(self, kind: RunKind, run_id: uuid.UUID) -> None: ...


class NullQueue:
    """Accepts work and does nothing: rows stay `queued` and are picked up at the next startup."""

    async def enqueue(self, kind: RunKind, run_id: uuid.UUID) -> None:
        log.warning("run_not_started", kind=kind, reason="no_runner")


class InProcessRunner:
    def __init__(self, concurrency: int) -> None:
        self._semaphore = asyncio.Semaphore(concurrency)
        self._handlers: dict[RunKind, Handler] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self.active = 0
        self.peak = 0  # highest number of runs seen at once (WF-03)

    def register(self, kind: RunKind, handler: Handler) -> None:
        self._handlers[kind] = handler

    async def enqueue(self, kind: RunKind, run_id: uuid.UUID) -> None:
        handler = self._handlers.get(kind)
        if handler is None:
            log.info("run_not_started", kind=kind, reason="no_handler")
            return
        task = asyncio.create_task(self._run(kind, handler, run_id), name=f"{kind}:{run_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, kind: RunKind, handler: Handler, run_id: uuid.UUID) -> None:
        async with self._semaphore:
            self.active += 1
            self.peak = max(self.peak, self.active)
            try:
                await handler(run_id)
            except Exception:  # the handler records failures itself; never let a task die loudly
                log.exception("run_crashed", kind=kind, run_id=str(run_id))
            finally:
                self.active -= 1

    async def drain(self) -> None:
        """Wait until every queued and running task has finished (tests, graceful shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def aclose(self) -> None:
        """Cancel running work; the checkpoints let the next process resume it."""
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)
