import asyncio
import time

import httpx
import pytest
from sqlalchemy import update

from agent.memory.store import Conflict, StateStore
from agent.planner.providers import MockProvider
from agent.runtime.engine import Runtime
from agent.runtime.models import ExecutionRequest, State, Action, Limits
from agent.runtime.worker import Worker
from gateway.app import create_app
from tools.registry.core import Principal


def create(store, principal, intent='profile', mode='AGENT', background=False):
    request = ExecutionRequest(intent=intent, mode=mode, background=background, limits=Limits(max_steps=30))
    state = State.new(request, principal.user_id)
    state.execution_permissions = sorted(principal.permissions)
    return store.create(state, '', request.model_dump())


async def test_fallback_and_evidence_feedback(stack, tmp_path):
    gateway, principal = stack
    store = StateStore(f'sqlite:///{tmp_path}/fallback.db')
    original = gateway.adapter.execute
    async def fail_search(tool, *args):
        if tool.name == 'search':
            raise httpx.ConnectError('offline')
        return await original(tool, *args)
    gateway.adapter.execute = fail_search
    state = await Runtime(gateway, MockProvider(), store).run(create(store, principal, 'find laptop'), principal)
    assert state.status == 'COMPLETED', state.final_response
    assert state.tool_results['index']['ok']
    assert not state.tool_results['search']['ok']
    assert state.final_response['products'][0]['id'] == 'laptop-1'


async def test_supervisor_two_specialists_and_global_budget(stack, tmp_path):
    gateway, principal = stack
    store = StateStore(f'sqlite:///{tmp_path}/multi.db')
    state = await Runtime(gateway, MockProvider(), store).run(create(store, principal, 'find laptop and investigate simulation regression', 'SUPERVISOR'), principal)
    assert state.status == 'COMPLETED', state.final_response
    assert [h['delegated_to'] for h in state.execution_history if 'delegated_to' in h] == ['search', 'analysis']
    assert state.tool_calls == 8
    assert state.token_usage == state.current_step * 20
    state = create(store, principal, 'find laptop', 'SUPERVISOR')
    lease = store.acquire(state)
    state.limits.max_steps = 2
    store.save(state, lease)
    store.release(state, lease)
    result = await Runtime(gateway, MockProvider(), store).run(state, principal)
    assert result.final_response['reason'] == 'BUDGET_EXHAUSTED'


async def test_specialist_cannot_escalate(stack, tmp_path):
    gateway, principal = stack
    store = StateStore(f'sqlite:///{tmp_path}/scope.db')
    state = create(store, principal)
    lease = store.acquire(state)
    state.active_agent = 'search'
    store.save(state, lease)
    store.release(state, lease)
    class Escape:
        async def decide(self, *args):
            return Action(type='CALL_TOOL', calls=[{'name': 'metrics', 'parameters': {}}]), 1
    result = await Runtime(gateway, Escape(), store).run(state, principal)
    assert result.final_response['reason'] == 'POLICY_VIOLATION'
    assert not result.tool_results


async def test_durable_queue_reclaims_crashed_worker_and_fences_stale_writes(stack, tmp_path):
    gateway, principal = stack
    store = StateStore(f'sqlite:///{tmp_path}/crash.db', lease_seconds=.06)
    state = create(store, principal, background=True)
    first = store.queue.claim()
    lease = store.acquire(state)
    state.status = 'PLANNING'
    store.save(state, lease)
    # Simulate SIGKILL: neither lease is released and both expire durably.
    await asyncio.sleep(.08)
    restarted = StateStore(str(store.engine.url), lease_seconds=.06)
    worker = Worker(Runtime(gateway, MockProvider(), restarted), principal.permissions)
    assert await worker.run_once()
    assert restarted.get(state.execution_id, principal.user_id).status == 'COMPLETED'
    with pytest.raises(Conflict):
        store.save(state, lease)
    store.queue.finish(first)  # stale queue token cannot acknowledge another worker's job
    assert restarted.queue.claim() is None


async def test_lease_heartbeat_prevents_duplicate_takeover(stack, tmp_path):
    gateway, principal = stack
    store = StateStore(f'sqlite:///{tmp_path}/heartbeat.db', lease_seconds=.09)
    state = create(store, principal, background=True)
    class Slow(MockProvider):
        async def decide(self, *args):
            await asyncio.sleep(.15)
            return await super().decide(*args)
    worker = Worker(Runtime(gateway, Slow(), store), principal.permissions)
    task = asyncio.create_task(worker.run_once())
    await asyncio.sleep(.13)
    assert store.queue.claim() is None
    with pytest.raises(Conflict):
        store.acquire(store.get(state.execution_id, principal.user_id))
    await task
    assert store.get(state.execution_id, principal.user_id).status == 'COMPLETED'


async def test_async_api_dispatch_and_cancellation(stack, tmp_path):
    gateway, principal = stack
    store = StateStore(f'sqlite:///{tmp_path}/queueapi.db')
    app = create_app(tool_gateway=gateway, store=store)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://api', headers={'Authorization': 'Bearer local-development-token'}) as client:
            r = await client.post('/executions', json={'intent': 'profile'})
            assert r.status_code == 202
            execution_id = r.json()['execution_id']
            assert r.json()['status'] == 'PENDING'
            await client.post(f'/executions/{execution_id}/cancel')
            assert await Worker(app.state.runtime, principal.permissions).run_once()
            assert store.get(execution_id, 'demo').status == 'CANCELLED'


async def test_approved_write_replay_after_remote_commit_has_one_effect(stack, tmp_path, monkeypatch):
    import hashlib
    import json
    from agent.memory.approvals import Approvals
    gateway, principal = stack
    store = StateStore(f'sqlite:///{tmp_path}/writecrash.db', lease_seconds=.06)
    state = create(store, principal, 'submit job', 'SUPERVISOR', background=True)
    lease = store.acquire(state)
    state.active_agent = 'operation'
    state.pending_action = Action(type='CALL_TOOL', calls=[{'name': 'job', 'parameters': {'user_id': principal.user_id, 'task': 'submit job'}}])
    state.tool_calls, state.current_step = 1, 1
    approvals = Approvals(store.engine)
    state.approval_id = approvals.request(state, state.pending_action)
    approvals.decide(state.approval_id, 'reviewer', True)
    store.save(state, lease)
    call = state.pending_action.calls[0]
    fingerprint = hashlib.sha256(json.dumps(call.model_dump(), sort_keys=True).encode()).hexdigest()
    committed = await gateway.invoke('job', call.parameters, principal, f'{state.execution_id}:{fingerprint}', approval_check=lambda: approvals.valid(state.approval_id, state, state.pending_action))
    assert committed.ok
    # Remote transaction committed; worker dies before saving ToolResult or releasing its lease.
    await asyncio.sleep(.08)
    assert await Worker(Runtime(gateway, MockProvider(), store), principal.permissions).run_once()
    recovered = store.get(state.execution_id, principal.user_id)
    assert recovered.status == 'COMPLETED', recovered.final_response
    assert recovered.tool_results['job']['data']['operation_id'] == committed.data['operation_id']
    from services.operations import Operations
    from sqlalchemy import func, select
    effects = Operations()
    with effects.engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(effects.table)).scalar_one() == 1
