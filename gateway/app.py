import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
from collections import defaultdict, deque
from pydantic import Field, field_validator

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response

from agent.memory.store import Conflict, StateStore
from agent.planner.config import build_provider
from gateway.auth import Authentication
from agent.router.intent import route
from agent.runtime.engine import Runtime
from agent.runtime.models import ExecutionRequest, State
from gateway.catalog import build_registry
from gateway.workflow import product_workflow
from observability.instrumentation import configure_tracing, instrument, headers as trace_headers
from services.models import Schema
from tools.adapters.http import HTTPAdapter
from tools.gateway import ToolGateway
from tools.registry.core import Principal


class MemoryText(Schema):
    text: str = Field(min_length=1, max_length=2000)

    @field_validator('text')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('memory text cannot be blank')
        return value.strip()


class MemoryWrite(MemoryText):
    kind: str = Field(pattern='^(note|preference)$')
    text: str = Field(min_length=1, max_length=2000)
    ttl_seconds: int = Field(default=2592000, ge=1, le=31536000)


class MemoryRevision(MemoryText):
    version: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=2000)
    ttl_seconds: int = Field(default=2592000, ge=1, le=31536000)


class Invocation(Schema):
    parameters: dict


class ApprovalDecision(Schema):
    approve: bool


class Clarification(Schema):
    intent: str = Field(min_length=1, max_length=4000)


def create_app(tool_gateway=None, store=None, provider=None):
    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(limits=httpx.Limits(max_connections=64)) as client:
            app.state.tools = tool_gateway or ToolGateway(build_registry(), HTTPAdapter(client))
            app.state.store = store or StateStore(os.getenv("DATABASE_URL", "sqlite:///executions.db"))
            configured_provider = provider or build_provider(client)
            app.state.runtime = Runtime(app.state.tools, configured_provider, app.state.store)
            if os.getenv('LLM_JUDGE', '').lower() == 'true':
                from agent.evaluator.judge import OpenAIJudge
                app.state.runtime.judge = OpenAIJudge(configured_provider)
            yield

    app = FastAPI(title="Agent Microservices", lifespan=lifespan)
    configure_tracing()
    instrument(app, "gateway")
    buckets = defaultdict(deque)
    auth = Authentication()

    async def authenticate(authorization: str = Header(default="")):
        principal = auth.authenticate(authorization)
        now = time.monotonic()
        queue = buckets[principal.user_id]
        while queue and queue[0] < now - 60:
            queue.popleft()
        if len(queue) >= 120:
            raise HTTPException(429, "rate limit exceeded")
        queue.append(now)
        return principal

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

    @app.post('/memories', status_code=201)
    async def create_memory(body: MemoryWrite, principal=Depends(authenticate)):
        return app.state.store.memory.create(principal, body.kind, body.text, body.ttl_seconds)

    @app.get('/memories')
    async def recall_memory(query: str = Query(default='', max_length=1000), limit: int = Query(default=5, ge=1, le=20), principal=Depends(authenticate)):
        return app.state.store.memory.recall(principal, query, limit, max_bytes=32000)

    @app.patch('/memories/{memory_id}')
    async def revise_memory(memory_id: str, body: MemoryRevision, principal=Depends(authenticate)):
        try:
            return app.state.store.memory.revise(principal, memory_id, body.version, body.text, body.ttl_seconds)
        except KeyError:
            raise HTTPException(404, 'memory not found or not editable') from None

    @app.delete('/memories/{memory_id}', status_code=204)
    async def forget_memory(memory_id: str, principal=Depends(authenticate)):
        if not app.state.store.memory.forget(principal, memory_id):
            raise HTTPException(404, 'memory not found')
        return Response(status_code=204)

    @app.post("/execute")
    async def execute(body: ExecutionRequest, principal=Depends(authenticate), idempotency_key: str = Header(default="", max_length=200)):
        request_started = datetime.now(timezone.utc)
        selected = route(body.intent, body.mode)
        if body.background and selected == "STATIC":
            raise HTTPException(422, "background tasks require AGENT or SUPERVISOR mode")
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
        initial.trace_headers = trace_headers()
        initial.execution_permissions = sorted(principal.permissions)
        initial.deadline = request_started + timedelta(seconds=body.limits.deadline_seconds)
        state = app.state.store.create(initial, idempotency_key, body.model_dump())
        if not body.background:
            state = await app.state.runtime.run(state, principal)
        return {"mode": selected, **state.model_dump(), "remaining_budget": state.remaining_budget}

    @app.post("/executions", status_code=202)
    async def submit(body: ExecutionRequest, principal=Depends(authenticate), idempotency_key: str = Header(default="", max_length=200)):
        return await execute(body.model_copy(update={"background": True}), principal, idempotency_key)

    def owned(execution_id, principal):
        try:
            return app.state.store.get(execution_id, principal.user_id)
        except KeyError:
            raise HTTPException(404, "execution not found") from None

    @app.get("/executions/{execution_id}")
    async def get_execution(execution_id: str, principal=Depends(authenticate)):
        state = owned(execution_id, principal)
        app.state.runtime.attach_recovery(state)
        return state

    @app.post("/executions/{execution_id}/resume")
    async def resume(execution_id: str, principal=Depends(authenticate)):
        from agent.runtime.engine import TERMINAL
        state = owned(execution_id, principal)
        if state.background and state.status not in TERMINAL:
            lease = app.state.store.acquire(state)
            try:
                app.state.store.queue.requeue(state)
            finally:
                app.state.store.release(state, lease)
            return state
        return await app.state.runtime.run(state, principal)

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
            with app.state.store.engine.begin() as connection:
                app.state.store.save(state, lease, connection)
                if state.background:
                    app.state.store.queue.requeue(state, connection)
        finally:
            app.state.store.release(state, lease)
        if state.background:
            return state
        return await app.state.runtime.run(state, principal)

    @app.get("/approvals/{approval_id}")
    async def get_approval(approval_id: str, principal=Depends(authenticate)):
        try:
            approval = app.state.runtime.approvals.get(approval_id)
        except KeyError:
            raise HTTPException(404, "approval not found") from None
        if approval['owner'] != principal.user_id and 'operations:approve' not in principal.permissions:
            raise HTTPException(404, "approval not found")
        return approval

    @app.post("/approvals/{approval_id}/decision")
    async def decide_approval(approval_id: str, body: ApprovalDecision, principal=Depends(authenticate)):
        if 'operations:approve' not in principal.permissions:
            raise HTTPException(403, "approval permission required")
        try:
            approval = app.state.runtime.approvals.get(approval_id)
            state = app.state.store.get(approval['execution_id'], approval['owner'])
        except KeyError:
            raise HTTPException(404, "approval not found") from None
        if state.status != 'WAITING_FOR_APPROVAL' or state.approval_id != approval_id:
            raise HTTPException(409, "execution is not awaiting this approval")
        # Fence a worker before deciding; cancellation or a stale reviewer cannot revive execution.
        lease = app.state.store.acquire(state)
        try:
            with app.state.store.engine.begin() as connection:
                try:
                    app.state.runtime.approvals.decide(approval_id, principal.user_id, body.approve, connection)
                except PermissionError as exc:
                    raise HTTPException(403, str(exc)) from None
                state.status = 'PENDING' if body.approve else 'FAILED'
                state.final_response = None if body.approve else {'reason': 'APPROVAL_REJECTED'}
                app.state.store.save(state, lease, connection)
                if body.approve and state.background:
                    app.state.store.queue.requeue(state, connection)
        finally:
            app.state.store.release(state, lease)
        logging.getLogger('framework.audit').info(json.dumps({'event': 'approval_decision',
            'approval_id': approval_id, 'execution_id': state.execution_id, 'requester': state.user_id,
            'reviewer': principal.user_id, 'approved': body.approve}))
        if body.approve:
            if not state.background:
                # The execution always runs as its requester, never with approver privileges.
                requester = Principal(state.user_id, frozenset(state.execution_permissions or []) & auth.permissions)
                state = await app.state.runtime.run(state, requester)
        return state

    @app.post('/executions/{execution_id}/compensate')
    async def recover_effects(execution_id: str, principal=Depends(authenticate)):
        state = owned(execution_id, principal)
        if state.status not in {'FAILED', 'CANCELLED'}:
            raise HTTPException(409, 'only failed/cancelled workflows may settle approved compensations')
        return await app.state.runtime.run(state, principal)

    @app.post("/executions/{execution_id}/cancel")
    async def cancel(execution_id: str, principal=Depends(authenticate)):
        owned(execution_id, principal)
        state = app.state.store.cancel(execution_id, principal.user_id)
        if state.background:
            app.state.store.queue.requeue(state, allow_running=False)
            return state
        try:
            return await app.state.runtime.run(state, principal)
        except Conflict:
            return state

    return app


app = create_app()
