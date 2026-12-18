from httpx import AsyncClient

from tests.conftest import CSRF


async def test_live_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_live_rejects_wrong_method(client: AsyncClient) -> None:
    response = await client.post("/api/v1/health/live", headers=CSRF)
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


async def test_unknown_route_is_404(client: AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist")
    assert response.status_code == 404


async def test_openapi_served_under_api_prefix(client: AsyncClient) -> None:
    response = await client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    assert "/api/v1/health/live" in response.json()["paths"]


async def test_docs_not_served_at_root(client: AsyncClient) -> None:
    # Only the /api/* prefix is proxied by Next.js; nothing should live at the root.
    assert (await client.get("/docs")).status_code == 404
    assert (await client.get("/openapi.json")).status_code == 404
