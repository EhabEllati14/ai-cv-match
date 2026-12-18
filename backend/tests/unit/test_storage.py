import uuid
from pathlib import Path

import httpx
import pytest

from app.services.storage import LocalFileStore, SupabaseFileStore, new_key


async def test_local_roundtrip_and_session_delete(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path)
    sid = uuid.uuid4()
    key = new_key(sid, "pdf")
    await store.put(key, b"%PDF", "application/pdf")
    assert await store.get(key) == b"%PDF"
    await store.delete_session(sid)
    assert not (tmp_path / str(sid)).exists()
    await store.delete_session(sid)  # idempotent


@pytest.mark.parametrize(
    "key",
    [
        "../etc/passwd",
        "a/../../x.pdf",
        f"{uuid.uuid4()}/../../x.pdf",
        f"{uuid.uuid4()}/short.pdf",
        f"{uuid.uuid4()}/{'a' * 30}.exe",
        "C:/Windows/x.pdf",
    ],
)
async def test_path_traversal_keys_rejected(tmp_path: Path, key: str) -> None:
    store = LocalFileStore(tmp_path)
    with pytest.raises(ValueError, match="invalid storage key"):
        await store.put(key, b"x", "application/pdf")


def test_new_key_rejects_other_extensions() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        new_key(uuid.uuid4(), "html")


def test_new_keys_are_unique_and_prefixed() -> None:
    sid = uuid.uuid4()
    keys = {new_key(sid, "docx") for _ in range(100)}
    assert len(keys) == 100
    assert all(k.startswith(f"{sid}/") for k in keys)


async def test_supabase_store_calls_rest_api() -> None:
    sid = uuid.uuid4()
    key = new_key(sid, "pdf")
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        assert request.headers["authorization"] == "Bearer service"
        if request.url.path.endswith("/object/list/cv-files"):
            return httpx.Response(200, json=[{"name": key.split("/")[1]}])
        if request.method == "GET" and "/object/" in request.url.path:
            return httpx.Response(200, content=b"data")
        return httpx.Response(200, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    store = SupabaseFileStore("https://proj.supabase.co", "service", "cv-files", client)
    await store.put(key, b"data", "application/pdf")
    assert await store.get(key) == b"data"
    await store.delete_session(sid)
    assert await store.ping()
    assert ("DELETE", "/storage/v1/object/cv-files") in calls
