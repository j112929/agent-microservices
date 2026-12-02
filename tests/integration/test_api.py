import httpx

from agent.memory.store import StateStore
from gateway.app import create_app


async def test_authenticated_api_and_idempotency(stack, tmp_path):
    gateway, _ = stack
    app = create_app(tool_gateway=gateway, store=StateStore(f"sqlite:///{tmp_path}/api.db"))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client:
            assert (await client.get("/tools")).status_code == 401
            headers = {"Authorization": "Bearer local-development-token", "idempotency-key": "a"}
            r = await client.post("/execute", json={"intent": "find laptop"}, headers=headers)
            assert r.status_code == 200, r.text
            assert r.json()["status"] == "COMPLETED"
            again = await client.post("/execute", json={"intent": "find laptop"}, headers=headers)
            assert again.json()["execution_id"] == r.json()["execution_id"]
            hybrid = await client.post("/execute", json={"intent": "find laptop", "mode": "HYBRID"}, headers=headers)
            assert hybrid.json()["mode"] == "STATIC"
            forbidden = await client.post("/tools/profile/invoke", json={"parameters": {"user_id": "someone-else"}}, headers=headers)
            assert forbidden.status_code == 403
