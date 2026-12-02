"""Opt-in acceptance test. Never prints provider credentials or token contents."""
import os
import httpx
import pytest

from agent.evaluator.judge import OpenAIJudge
from agent.memory.store import StateStore
from agent.planner.config import build_provider
from agent.runtime.engine import Runtime
from agent.runtime.models import ExecutionRequest, Limits, State


@pytest.mark.skipif(os.getenv('RUN_LIVE_LLM') != '1', reason='set RUN_LIVE_LLM=1 and provider configuration for external-model acceptance')
async def test_external_model_plans_and_judges_profile(stack, tmp_path):
    gateway, principal = stack
    async with httpx.AsyncClient() as client:
        provider = build_provider(client)
        assert hasattr(provider, 'complete'), 'configure LLM_PROVIDER=openai'
        store = StateStore(f'sqlite:///{tmp_path}/live.db')
        request = ExecutionRequest(intent='Get my profile preferences.', limits=Limits(max_tokens=50000, deadline_seconds=120))
        state = store.create(State.new(request, principal.user_id), '', request.model_dump())
        result = await Runtime(gateway, provider, store, OpenAIJudge(provider)).run(state, principal)
        assert result.status == 'COMPLETED'
        assert result.tool_results['profile']['ok']
        assert result.token_usage > 0
