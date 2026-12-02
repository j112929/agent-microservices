import asyncio
import os
from uuid import uuid4

import pytest
from agent.memory.store import Conflict, StateStore
from agent.planner.providers import MockProvider
from agent.runtime.engine import Runtime
from agent.runtime.models import ExecutionRequest, State
from agent.runtime.worker import Worker
from tools.registry.core import Principal


@pytest.mark.skipif(not os.getenv('TEST_DATABASE_URL'), reason='set TEST_DATABASE_URL for real PostgreSQL concurrency acceptance')
async def test_postgres_queue_takeover_fences_old_worker(stack):
    gateway, _ = stack
    principal = Principal('pg-' + str(uuid4()), frozenset({'profile:read'}))
    store = StateStore(os.environ['TEST_DATABASE_URL'], lease_seconds=.08)
    request = ExecutionRequest(intent='profile', background=True)
    state = State.new(request, principal.user_id)
    state.execution_permissions = sorted(principal.permissions)
    store.create(state, '', request.model_dump())
    claimed = store.queue.claim()
    assert claimed['execution_id'] == state.execution_id
    lease = store.acquire(state)
    state.status = 'PLANNING'
    store.save(state, lease)
    await asyncio.sleep(.12)
    restarted = StateStore(os.environ['TEST_DATABASE_URL'], lease_seconds=.08)
    assert await Worker(Runtime(gateway, MockProvider(), restarted), principal.permissions).run_once()
    assert restarted.get(state.execution_id, principal.user_id).status == 'COMPLETED'
    with pytest.raises(Conflict):
        store.save(state, lease)
