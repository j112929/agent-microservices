import asyncio

import httpx
import pytest
from sqlalchemy import select, func

from agent.memory.store import StateStore
from agent.runtime.engine import Runtime
from agent.runtime.models import Action, ExecutionRequest, State
from services.operations import Operations


class WriteWorkflow:
    async def decide(self, state, tools):
        if state.active_agent == 'supervisor':
            return Action(type='DELEGATE', agent_role='operation'), 10
        if 'job' not in state.tool_results:
            return Action(type='CALL_TOOL', calls=[{'name': 'job', 'parameters': {'user_id': state.user_id, 'task': 'rerun'}}]), 10
        if 'storage' not in state.tool_results:
            return Action(type='CALL_TOOL', calls=[{'name': 'storage', 'parameters': {'user_id': state.user_id, 'task': 'report'}}]), 10
        return Action(type='ABORT'), 10


async def approve(runtime, state):
    assert state.pending_action.compensate_on_failure
    runtime.approvals.decide(state.approval_id, 'independent-reviewer', True)
    lease = runtime.store.acquire(state)
    state.status = 'PENDING'
    runtime.store.save(state, lease)
    runtime.store.release(state, lease)


async def prepared(stack, tmp_path):
    gateway, principal = stack
    store = StateStore(f'sqlite:///{tmp_path}/saga.db')
    request = ExecutionRequest(intent='submit job and store artifact', mode='SUPERVISOR')
    state = store.create(State.new(request, principal.user_id), '', request.model_dump())
    runtime = Runtime(gateway, WriteWorkflow(), store)
    state = await runtime.run(state, principal)
    await approve(runtime, state)
    state = await runtime.run(state, principal)
    assert state.status == 'WAITING_FOR_APPROVAL'  # first write applied; second awaits review
    return runtime, state, principal


async def test_failed_later_write_compensates_and_blocks_forward_replay(stack, tmp_path):
    runtime, state, principal = await prepared(stack, tmp_path)
    original = runtime.gateway.adapter.execute
    async def fail_storage(tool, *args):
        if tool.name == 'storage' and tool.service_endpoint.endswith('/execute'):
            raise httpx.ConnectError('injected forward failure')
        return await original(tool, *args)
    runtime.gateway.adapter.execute = fail_storage
    await approve(runtime, state)
    result = await runtime.run(state, principal)
    assert result.status == 'FAILED'
    rows = runtime.saga.rows(result)
    assert len(rows) == 2
    assert all(row['status'] == 'COMPENSATED' for row in rows)
    assert result.final_response['evidence']['job']['status'] == 'compensated'
    assert runtime.store.memory.recall(principal) == []  # failed workflows do not become successful memories
    row = next(row for row in rows if row['tool'] == 'job')
    from services.models import OperationRequest
    from fastapi import HTTPException
    import json
    with pytest.raises(HTTPException) as error:
        Operations().execute('job', OperationRequest(**json.loads(row['parameters'])), row['key'])
    assert error.value.status_code == 409


async def test_compensation_crash_after_commit_recovers_without_resurrection(stack, tmp_path):
    runtime, state, principal = await prepared(stack, tmp_path)
    state = runtime.store.cancel(state.execution_id, state.user_id)
    runtime.saga.begin(state, 'CANCELLED')
    original = runtime.gateway.adapter.execute
    async def die_after_reversal(tool, *args):
        data = await original(tool, *args)
        if tool.service_endpoint.endswith('/compensate'):
            raise asyncio.CancelledError
        return data
    runtime.gateway.adapter.execute = die_after_reversal
    with pytest.raises(asyncio.CancelledError):
        await runtime.saga.settle(state, runtime.gateway, principal, runtime.approvals)
    assert runtime.saga.rows(state)[0]['status'] == 'UNDO_PENDING'
    stale = runtime.saga.rows(state)[0]
    runtime.gateway.adapter.execute = original
    restarted = Runtime(runtime.gateway, WriteWorkflow(), StateStore(str(runtime.store.engine.url)))
    result = await restarted.run(restarted.store.get(state.execution_id, principal.user_id), principal)
    assert result.status == 'CANCELLED'
    assert restarted.saga.rows(result)[0]['status'] == 'COMPENSATED'
    runtime.saga._finish(stale, 'UNDO_PENDING', {'error': 'stale worker'})
    assert restarted.saga.rows(result)[0]['status'] == 'COMPENSATED'
    effects = Operations()
    with effects.engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(effects.reversals)).scalar_one() == 1


async def test_unavailable_reversal_is_explicit_manual_recovery(stack, tmp_path):
    runtime, state, principal = await prepared(stack, tmp_path)
    original = runtime.gateway.adapter.execute
    async def unavailable(tool, *args):
        if tool.service_endpoint.endswith('/compensate'):
            raise httpx.ConnectError('recovery service unavailable')
        return await original(tool, *args)
    runtime.gateway.adapter.execute = unavailable
    state = runtime.store.cancel(state.execution_id, state.user_id)
    for _ in range(4):
        state = await runtime.run(runtime.store.get(state.execution_id, principal.user_id), principal)
    report = runtime.saga.report(state)
    assert report[0]['status'] == 'MANUAL_REQUIRED'
    assert report[0]['attempts'] == 3
    assert not runtime.saga.retryable(state)


async def test_undo_before_late_forward_creates_tombstone(tmp_path):
    from services.models import OperationRequest
    from fastapi import HTTPException
    operations = Operations(f'sqlite:///{tmp_path}/tombstone.db')
    body = OperationRequest(user_id='alice', task='slow rerun')
    first = operations.compensate('job', body, 'late-key')
    assert operations.compensate('job', body, 'late-key').operation_id == first.operation_id
    with pytest.raises(HTTPException) as error:
        operations.execute('job', body, 'late-key')
    assert error.value.status_code == 409
