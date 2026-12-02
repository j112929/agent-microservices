import json

import httpx
import pytest

from agent.planner.providers import OpenAIProvider
from agent.runtime.models import BudgetExceeded, ExecutionRequest, Limits, State
from observability.redaction import redact


async def test_openai_compatible_provider():
    async def respond(request):
        body = json.loads(request.content)
        assert body["response_format"]["json_schema"]["name"] == "action"
        assert body["max_tokens"] > 0
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"type":"RESPOND","agent_role":null,"calls":[],"message":""}'}}], "usage": {"total_tokens": 10}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenAIProvider(client, "https://provider.example/v1", "test", "test-model")
        state = State.new(ExecutionRequest(intent="profile", limits=Limits(max_tokens=10000)), "demo")
        action, tokens = await provider.decide(state, [])
        assert action.type == "RESPOND" and tokens == 10
        state.limits.max_tokens = 100
        with pytest.raises(BudgetExceeded):
            await provider.decide(state, [])


def test_nested_credential_redaction():
    assert redact({"nested": [{"api_key": "sensitive", "price": 5}]}) == {"nested": [{"api_key": "[REDACTED]", "price": 5}]}


async def test_supervisor_missing_target_is_repairable_model_format_error():
    from agent.runtime.models import ExecutionRequest, State, Limits
    async def reply(request):
        body = json.loads(request.content)
        schema = body['response_format']['json_schema']['schema']
        assert 'agent_role' in schema['required']
        assert 'CALL_TOOL' not in schema['properties']['type']['enum']
        return httpx.Response(200, json={'choices': [{'message': {'content': '{"type":"DELEGATE"}'}}], 'usage': {'total_tokens': 10}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        provider = OpenAIProvider(client, 'https://model.example/v1', 'fixture', 'fixture')
        state = State.new(ExecutionRequest(intent='find laptop', mode='SUPERVISOR', limits=Limits(max_tokens=50000)), 'demo')
        with pytest.raises(ValueError, match='violates schema'):
            await provider.decide(state, [])


async def test_provider_rate_limit_retry_is_bounded():
    calls = 0
    async def limited(request):
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={'retry-after': '0'}, json={'error': {'code': 'rate_limit_exceeded'}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(limited)) as client:
        provider = OpenAIProvider(client, 'https://model.example/v1', 'fixture', 'fixture')
        state = State.new(ExecutionRequest(intent='profile', limits=Limits(max_tokens=50000)), 'demo')
        with pytest.raises(httpx.HTTPStatusError):
            await provider.decide(state, [])
    assert calls == 3


def test_completed_specialist_is_not_delegated_again():
    state = State.new(ExecutionRequest(intent='find laptop and investigate simulation regression', mode='SUPERVISOR'), 'demo')
    state.tool_results = {'profile': {'ok': True, 'data': {'user_id': 'demo', 'preferences': []}},
                          'search': {'ok': True, 'data': {'products': []}}}
    schema = OpenAIProvider.action_schema(state)
    assert schema['properties']['agent_role']['enum'] == ['analysis']
    state.active_agent = 'search'
    assert OpenAIProvider.action_schema(state)['properties']['type']['enum'] == ['RETURN']
