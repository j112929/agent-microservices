import asyncio
import hmac
import os
import time
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
from collections import defaultdict, deque
from pydantic import Field

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response

from agent.memory.store import Conflict, StateStore
from agent.planner.providers import MockProvider, OpenAIProvider
from agent.router.intent import route
from agent.runtime.engine import Runtime
from agent.runtime.models import ExecutionRequest, State
from gateway.catalog import build_registry
from gateway.workflow import product_workflow
from observability.instrumentation import configure_tracing, instrument
from services.models import Schema
from tools.adapters.http import HTTPAdapter
from tools.gateway import ToolGateway
from tools.registry.core import Principal


class Invocation(Schema):
    parameters: dict


class Clarification(Schema):
    intent: str = Field(min_length=1, max_length=4000)


def create_app(tool_gateway=None, store=None, provider=None):
    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(limits=httpx.Limits(max_connections=64)) as client:
            app.state.tools = tool_gateway or ToolGateway(build_registry(), HTTPAdapter(client))
            app.state.store = store or StateStore(os.getenv("DATABASE_URL", "sqlite:///executions.db"))
            configured_provider = provider or MockProvider()
            if provider is None and os.getenv("LLM_BASE_URL"):
                configured_provider = OpenAIProvider(client, os.environ["LLM_BASE_URL"], os.getenv("LLM_API_KEY", ""), os.environ["LLM_MODEL"])
            app.state.runtime = Runtime(app.state.tools, configured_provider, app.state.store)
            yield

    app = FastAPI(title="Agent Microservices", lifespan=lifespan)
    configure_tracing()
    instrument(app, "gateway")
    buckets = defaultdict(deque)
    token = os.getenv("API_TOKEN", "local-development-token")
    # Local demo identity. Production identity mapping belongs to the auth backend.
    permissions = frozenset(os.getenv("API_PERMISSIONS", "search:read profile:read inventory:read pricing:read metrics:read config:read logs:read quality:read").split())

    async def authenticate(authorization: str = Header(default="")):
        if not hmac.compare_digest(authorization, "Bearer " + token):
            raise HTTPException(401, "invalid credentials")
        now = time.monotonic()
        queue = buckets["demo"]
        while queue and queue[0] < now - 60:
            queue.popleft()
        if len(queue) >= 120:
            raise HTTPException(429, "rate limit exceeded")
        queue.append(now)
        return Principal("demo", permissions)

    @app.exception_handler(Conflict)
    async def conflict_handler(request, exc):
        from starlette.responses import JSONResponse
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/metrics")
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/tools")
    async def tools(principal=Depends(authenticate)):
        return [t.llm_schema() for t in app.state.tools.registry.discover(principal)]

    @app.post("/tools/{name}/invoke")
    async def invoke(name: str, body: Invocation, principal=Depends(authenticate), idempotency_key: str = Header(default="")):
        if name == "profile" and body.parameters.get("user_id") != principal.user_id:
            raise HTTPException(403, "profile ownership mismatch")
        return await app.state.tools.invoke(name, body.parameters, principal, idempotency_key)

    @app.post("/execute")
    async def execute(body: ExecutionRequest, principal=Depends(authenticate), idempotency_key: str = Header(default="", max_length=200)):
        request_started = datetime.now(timezone.utc)
        selected = route(body.intent, body.mode)
        if selected == "STATIC":
            if not any(t in body.intent.lower() for t in ("laptop", "product", "笔记本", "商品")):
                raise HTTPException(422, "STATIC supports product discovery only")
            try:
                async with asyncio.timeout(body.limits.deadline_seconds):
                    result = await product_workflow(app.state.tools, principal, "laptop", body.max_price)
                    if body.mode != "HYBRID" or result["status"] == "completed":
                        return {"mode": selected, **result}
                    selected = "AGENT"
            except TimeoutError:
                raise HTTPException(504, "workflow deadline exceeded") from None
        initial = State.new(body, principal.user_id)
        initial.deadline = request_started + timedelta(seconds=body.limits.deadline_seconds)
        state = app.state.store.create(initial, idempotency_key, body.model_dump())
        state = await app.state.runtime.run(state, principal)
        return {"mode": selected, **state.model_dump(), "remaining_budget": state.remaining_budget}

    def owned(execution_id, principal):
        try:
            return app.state.store.get(execution_id, principal.user_id)
        except KeyError:
            raise HTTPException(404, "execution not found") from None

    @app.get("/executions/{execution_id}")
    async def get_execution(execution_id: str, principal=Depends(authenticate)):
        return owned(execution_id, principal)

    @app.post("/executions/{execution_id}/resume")
    async def resume(execution_id: str, principal=Depends(authenticate)):
        return await app.state.runtime.run(owned(execution_id, principal), principal)

    @app.post("/executions/{execution_id}/input")
    async def provide_input(execution_id: str, body: Clarification, principal=Depends(authenticate)):
        from datetime import datetime, timezone
        state = owned(execution_id, principal)
        if state.status != "WAITING_FOR_INPUT":
            raise HTTPException(409, "execution is not waiting for input")
        if state.deadline <= datetime.now(timezone.utc):
            raise HTTPException(409, "execution deadline expired; create a new execution")
        lease = app.state.store.acquire(state)
        try:
            state.user_intent = body.intent
            state.status = "PENDING"
            state.final_response = None
            app.state.store.save(state, lease)
        finally:
            app.state.store.release(state, lease)
        return await app.state.runtime.run(state, principal)

    @app.post("/executions/{execution_id}/cancel")
    async def cancel(execution_id: str, principal=Depends(authenticate)):
        owned(execution_id, principal)
        return app.state.store.cancel(execution_id, principal.user_id)

    return app


app = create_app()
