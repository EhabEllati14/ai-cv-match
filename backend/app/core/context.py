"""Request-scoped context (request id) shared by logging and error responses."""

import uuid
from contextvars import ContextVar

_request_id: ContextVar[str] = ContextVar("request_id", default="-")


def get_request_id() -> str:
    return _request_id.get()


def set_request_id(value: str) -> object:
    return _request_id.set(value)


def reset_request_id(token: object) -> None:
    _request_id.reset(token)  # type: ignore[arg-type]


# The pipeline run an LLM call belongs to, so `llm_calls` rows can be linked to it (WF-07).
# Set by the runner before a graph starts; LangGraph node tasks inherit it.
_run_ids: ContextVar[tuple[uuid.UUID | None, uuid.UUID | None]] = ContextVar("run_ids", default=(None, None))


def get_run_ids() -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """(analysis_id, generation_id) of the running pipeline, if any."""
    return _run_ids.get()


def set_run_ids(analysis_id: uuid.UUID | None, generation_id: uuid.UUID | None = None) -> object:
    return _run_ids.set((analysis_id, generation_id))


def reset_run_ids(token: object) -> None:
    _run_ids.reset(token)  # type: ignore[arg-type]
