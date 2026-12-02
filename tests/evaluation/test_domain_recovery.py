import httpx

from agent.evaluator.core import evaluate, Outcome
from agent.memory.store import StateStore
from agent.planner.providers import MockProvider
from agent.runtime.engine import Runtime
from agent.runtime.models import State, ExecutionRequest


async def test_metrics_and_logs_alternates_are_journaled_and_evaluated(stack, tmp_path):
    gateway, principal = stack
    original = gateway.adapter.execute
    async def fail_primaries(tool, *args):
        if tool.name in {'metrics', 'logs'}:
            raise httpx.ConnectError('primary unavailable')
        return await original(tool, *args)
    gateway.adapter.execute = fail_primaries
    store = StateStore(f'sqlite:///{tmp_path}/fallback.db')
    request = ExecutionRequest(intent='simulation regression')
    state = store.create(State.new(request, principal.user_id), '', request.model_dump())
    result = await Runtime(gateway, MockProvider(), store).run(state, principal)
    assert result.status == 'COMPLETED', result.final_response
    assert {event['fallback'] for event in result.execution_history if 'fallback' in event} == {'metrics_archive', 'logs_archive'}
    assert result.tool_calls == 6
    assert result.final_response['confirmed']['change_percent'] == -10


def test_numeric_regression_and_run_identity_must_agree():
    state = State.new(ExecutionRequest(intent='simulation regression'), 'demo')
    state.tool_results = {'metrics': {'ok': True, 'data': {'source': 'metrics', 'findings': {'baseline_score': 100, 'current_score': 90, 'change_percent': -20}}}}
    assert evaluate(state)[0] == Outcome.CONFLICTING_EVIDENCE
    state.tool_results['metrics']['data']['findings']['change_percent'] = -10
    state.tool_results['metrics']['data']['findings'].update(baseline='a', current='b')
    state.tool_results['logs'] = {'ok': True, 'data': {'source': 'logs', 'findings': {'baseline': 'other', 'current': 'b'}}}
    assert evaluate(state)[0] == Outcome.CONFLICTING_EVIDENCE


def test_disagreeing_sources_and_invalid_prices_are_not_accepted():
    state = State.new(ExecutionRequest(intent='find laptop'), 'demo')
    state.tool_results = {'pricing': {'ok': True, 'data': {'prices': {'laptop-1': 1000}}},
                          'pricing_cache': {'ok': True, 'data': {'prices': {'laptop-1': 1100}}}}
    assert evaluate(state)[0] == Outcome.CONFLICTING_EVIDENCE
    state.tool_results.pop('pricing_cache')
    state.tool_results['pricing']['data']['prices']['laptop-1'] = -5
    assert evaluate(state)[0] == Outcome.INVALID_RESULT


def test_failed_job_ack_and_unchanged_config_do_not_become_success_claims():
    state = State.new(ExecutionRequest(intent='submit job'), 'demo')
    state.tool_results = {'job': {'ok': True, 'data': {'operation_id': 'job-1', 'status': 'failed', 'task': 'rerun'}}}
    assert evaluate(state)[0] == Outcome.INVALID_RESULT
    state.user_intent = 'simulation regression'
    state.tool_results = {name: {'ok': True, 'data': {'source': name, 'findings': value}} for name, value in {
        'metrics': {'baseline_score': 100, 'current_score': 90, 'change_percent': -10, 'baseline': 'a', 'current': 'b'},
        'config': {'changed': {}, 'baseline': 'a', 'current': 'b'},
        'logs': {'warnings': [], 'baseline': 'a', 'current': 'b'},
        'quality': {'valid': True, 'baseline': 'a', 'current': 'b'}}.items()}
    outcome, response = evaluate(state)
    assert outcome == Outcome.SATISFIED
    assert response['hypotheses'] == []
    assert any('No configuration change' in message for message in response['uncertainties'])


async def test_authorization_failure_does_not_trigger_alternate(stack, tmp_path):
    gateway, principal = stack
    original = gateway.adapter.execute
    async def forbidden(tool, *args):
        if tool.name == 'metrics':
            response = httpx.Response(403, request=httpx.Request('POST', tool.service_endpoint))
            raise httpx.HTTPStatusError('denied', request=response.request, response=response)
        return await original(tool, *args)
    gateway.adapter.execute = forbidden
    store = StateStore(f'sqlite:///{tmp_path}/denied.db')
    request = ExecutionRequest(intent='simulation regression')
    state = store.create(State.new(request, principal.user_id), '', request.model_dump())
    result = await Runtime(gateway, MockProvider(), store).run(state, principal)
    assert result.status == 'FAILED'
    assert result.tool_results['metrics']['error'] == 'FORBIDDEN'
    assert 'metrics_archive' not in result.tool_results
