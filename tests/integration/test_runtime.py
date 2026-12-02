import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from agent.memory.store import Conflict, StateStore
from agent.planner.providers import MockProvider
from agent.runtime.engine import Runtime
from agent.runtime.models import Action, ExecutionRequest, Limits, State


@pytest.fixture
def store(tmp_path):
    return StateStore(f"sqlite:///{tmp_path}/state.db")


def new(store, principal, intent, limits=None):
    request = ExecutionRequest(intent=intent, limits=limits or Limits())
    state = store.create(State.new(request, principal.user_id), "", request.model_dump())
    return state


@pytest.mark.parametrize("intent,expected", [("find laptop", {"profile", "search", "pricing", "inventory"}),
    ("why simulation regressed 10%", {"metrics", "config", "logs", "quality"}), ("profile", {"profile"})])
async def test_paths(stack, store, intent, expected):
    gateway, principal = stack
    state = await Runtime(gateway, MockProvider(), store).run(new(store, principal, intent), principal)
    assert state.status == "COMPLETED"
    assert set(state.tool_results) == expected
    assert state.token_usage > 0
    if "laptop" in intent:
        assert state.final_response["products"][0]["id"] == "laptop-1"
    if "simulation" in intent:
        assert state.final_response["hypotheses"][0]["confirmed"] is False


async def test_limits_and_unknown_tool(stack, store):
    gateway, principal = stack
    class Loop:
        async def decide(self, state, tools):
            return Action(type="REPLAN"), 1
    state = await Runtime(gateway, Loop(), store).run(new(store, principal, "x", Limits(max_steps=2)), principal)
    assert state.current_step == 2
    assert state.final_response["reason"] == "BUDGET_EXHAUSTED"
    class Evil:
        async def decide(self, state, tools):
            return Action(type="CALL_TOOL", calls=[{"name": "shell", "parameters": {}}]), 1
    state = await Runtime(gateway, Evil(), store).run(new(store, principal, "x"), principal)
    assert state.final_response["reason"] == "POLICY_VIOLATION"
    assert not state.tool_results


async def test_cas_lease_cancellation_and_idempotency(stack, store):
    gateway, principal = stack
    request = ExecutionRequest(intent="profile")
    a = store.create(State.new(request, principal.user_id), "same", request.model_dump())
    b = store.create(State.new(request, principal.user_id), "same", request.model_dump())
    assert a.execution_id == b.execution_id
    with pytest.raises(Conflict):
        store.create(State.new(request, principal.user_id), "same", {"intent": "different"})
    lease = store.acquire(a)
    with pytest.raises(Conflict):
        store.acquire(b)
    store.save(a, lease)
    with pytest.raises(Conflict):
        store.save(b, lease)
    store.cancel(a.execution_id, principal.user_id)
    with pytest.raises(Conflict):
        store.save(a, lease)
    store.release(a, lease)
    result = await Runtime(gateway, MockProvider(), store).run(store.get(a.execution_id, principal.user_id), principal)
    assert result.status == "CANCELLED"


async def test_checkpoint_resume_does_not_repeat_success(stack, store):
    gateway, principal = stack
    state = new(store, principal, "profile")
    lease = store.acquire(state)
    result = await gateway.invoke("profile", {"user_id": principal.user_id}, principal)
    state.tool_results["profile"] = result.model_dump()
    store.save(state, lease)
    store.release(state, lease)
    # Reopen the same database, as a restarted worker would.
    restarted = StateStore(str(store.engine.url))
    result = await Runtime(gateway, MockProvider(), restarted).run(restarted.get(state.execution_id, principal.user_id), principal)
    assert result.status == "COMPLETED"
    assert result.tool_calls == 0


async def test_deadline_and_partial_evidence(stack, store):
    gateway, principal = stack
    class Slow:
        async def decide(self, state, tools):
            await asyncio.sleep(1)
    state = new(store, principal, "profile", Limits(deadline_seconds=0.02))
    state = await Runtime(gateway, Slow(), store).run(state, principal)
    assert state.final_response["reason"] == "DEADLINE_EXCEEDED"
    assert state.final_response["partial"]


async def test_parallelism(stack, store):
    gateway, principal = stack
    active, peak = 0, 0
    original = gateway.adapter.execute
    async def delayed(*args):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        try:
            return await original(*args)
        finally:
            active -= 1
    gateway.adapter.execute = delayed
    await Runtime(gateway, MockProvider(), store).run(new(store, principal, "simulation regression"), principal)
    assert peak == 4


async def test_cancellation_while_planning_stops_tool_scheduling(stack, store):
    gateway, principal = stack
    state = new(store, principal, "profile")
    class CancelDuringPlanning:
        async def decide(self, snapshot, tools):
            store.cancel(snapshot.execution_id, principal.user_id)
            return Action(type="CALL_TOOL", calls=[{"name": "profile", "parameters": {"user_id": principal.user_id}}]), 1
    result = await Runtime(gateway, CancelDuringPlanning(), store).run(state, principal)
    assert result.status == "CANCELLED"
    assert not result.tool_results


async def test_token_and_tool_limits(stack, store):
    gateway, principal = stack
    class TooManyTokens:
        async def decide(self, snapshot, tools):
            return Action(type="RESPOND"), 101
    result = await Runtime(gateway, TooManyTokens(), store).run(new(store, principal, "profile", Limits(max_tokens=100)), principal)
    assert result.final_response["reason"] == "TOKEN_BUDGET_EXHAUSTED"
    result = await Runtime(gateway, MockProvider(), store).run(new(store, principal, "find laptop", Limits(max_tool_calls=1)), principal)
    assert result.final_response["reason"] == "POLICY_VIOLATION"
    assert result.tool_calls == 0
