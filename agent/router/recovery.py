"""Bounded policy-selected read fallback; no mutation fallback or permission expansion."""
from agent.runtime.models import Action
from agent.coordination.roles import ROLE_TOOLS


def alternative(state, registry, principal):
    for tool in registry.discover(principal):
        if not tool.fallback_for or tool.name in state.tool_results:
            continue
        if state.active_agent != 'single' and tool.name not in ROLE_TOOLS.get(state.active_agent, frozenset()):
            continue
        failed = state.tool_results.get(tool.fallback_for)
        if not failed or failed['ok'] or failed.get('error') in {'FORBIDDEN', 'INVALID_INPUT', 'APPROVAL_REQUIRED'}:
            continue
        if not failed.get('retryable') and failed.get('error') not in {'INVALID_OUTPUT', 'CIRCUIT_OPEN'}:
            continue
        previous = next((call for event in reversed(state.execution_history) for call in event.get('action', {}).get('calls', [])
                         if call['name'] == tool.fallback_for), None)
        if previous:
            return Action(type='CALL_TOOL', calls=[{'name': tool.name, 'parameters': previous['parameters']}], message='Policy-selected equivalent read fallback')
    return None
