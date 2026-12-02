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
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"type":"RESPOND"}'}}], "usage": {"total_tokens": 10}})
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
