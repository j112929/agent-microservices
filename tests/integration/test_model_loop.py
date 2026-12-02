import json
import httpx

from agent.evaluator.judge import OpenAIJudge
from agent.memory.store import StateStore
from agent.planner.providers import OpenAIProvider
from agent.runtime.engine import Runtime
from agent.runtime.models import ExecutionRequest, Limits, State


async def test_openai_wire_loop_repairs_malformed_reply_and_judges_evidence(stack, tmp_path):
    gateway, principal = stack
    requests = []
    async def model(request):
        body = json.loads(request.content)
        context = json.loads(body['messages'][1]['content'])
        requests.append(context)
        if len(requests) == 1:
            return httpx.Response(200, json={'choices': [{'message': {'content': 'malformed'}}], 'usage': {'total_tokens': 25}})
        if 'tools' not in context:
            content = {'outcome': 'SATISFIED', 'reason': 'Profile comes from a validated tool result.'}
        elif 'profile' not in context['evidence_untrusted']:
            assert context['feedback']['outcome'] == 'INVALID_RESULT'
            content = {'type': 'CALL_TOOLS_PARALLEL', 'calls': [{'name': 'profile', 'parameters': {'user_id': 'demo'}}]}
        else:
            content = {'type': 'RESPOND'}
        if 'type' in content:
            content = {'agent_role': None, 'calls': [], 'message': '', **content}
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(content)}}], 'usage': {'total_tokens': 25}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        provider = OpenAIProvider(client, 'https://model.example/v1', 'fixture', 'fixture-model')
        store = StateStore(f'sqlite:///{tmp_path}/model.db')
        request = ExecutionRequest(intent='profile', limits=Limits(max_tokens=50000))
        state = store.create(State.new(request, 'demo'), '', request.model_dump())
        state = await Runtime(gateway, provider, store, OpenAIJudge(provider)).run(state, principal)
        assert state.status == 'COMPLETED', state.final_response
        assert state.final_response['judge']['outcome'] == 'SATISFIED'
        assert state.replans == 1
        assert state.token_usage > 100  # malformed response retains conservative reservation
        assert len(requests) == 4
