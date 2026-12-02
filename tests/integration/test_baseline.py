import httpx
import pytest

from gateway.workflow import product_workflow
from services.app import create_app


async def test_product_workflow(stack):
    gateway, principal = stack
    result = await product_workflow(gateway, principal, "laptop")
    assert result["status"] == "completed"
    assert [p["id"] for p in result["products"]] == ["laptop-1"]
    assert len(result["evidence"]) == 4


@pytest.mark.parametrize("name", ["search", "profile", "inventory", "pricing"])
async def test_health_and_request_id(name):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(name)), base_url="http://test") as c:
        r = await c.get("/health", headers={"x-request-id": "trace-123"})
        assert r.status_code == 200
        assert r.headers["x-request-id"] == "trace-123"


async def test_failure_injection():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app("search", failure_rate=1)), base_url="http://test") as c:
        assert (await c.post("/execute", json={"query": "laptop"})).status_code == 503
