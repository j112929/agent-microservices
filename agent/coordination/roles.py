from tools.registry.core import Principal

ROLE_TOOLS = {
    'search': frozenset({'search', 'index', 'profile', 'pricing', 'inventory', 'pricing_cache'}),
    'analysis': frozenset({'metrics', 'config', 'logs', 'quality', 'metrics_archive', 'logs_archive'}),
    'operation': frozenset({'job', 'storage'}),
    'supervisor': frozenset(),
}


def scoped_principal(state, principal, registry):
    if state.active_agent == 'single':
        return principal
    allowed = ROLE_TOOLS.get(state.active_agent, frozenset())
    permissions = frozenset(p for tool in registry.discover(principal) if tool.name in allowed for p in tool.required_permissions)
    return Principal(principal.user_id, permissions)


class SupervisorMock:
    """Delegates to separate specialist planner turns; never invokes business tools."""
    def reserve_tokens(self, state, tools):
        return 20

    async def decide(self, state, tools):
        from agent.runtime.models import Action
        intent = state.user_intent.lower()
        groups = []
        if any(t in intent for t in ('laptop', 'product', 'profile', '笔记本', '商品', '偏好')):
            groups.append('search')
        if any(t in intent for t in ('simulation', 'regress', '仿真', '回归')):
            groups.append('analysis')
        if any(t in intent for t in ('job', 'store', 'storage', '作业', '保存')):
            groups.append('operation')
        completed = {entry['agent_return'] for entry in state.execution_history if 'agent_return' in entry}
        for role in groups:
            if role not in completed:
                return Action(type='DELEGATE', agent_role=role), 20
        return Action(type='RESPOND' if groups else 'ASK_CLARIFICATION', message='请说明要搜索、分析或执行的任务。'), 20


def required_by_role(state):
    intent = state.user_intent.lower()
    needs = {'search': set(), 'analysis': set(), 'operation': set()}
    if any(t in intent for t in ('laptop', 'product', '笔记本', '商品')):
        needs['search'] = {'profile', 'search', 'pricing', 'inventory'}
        result = state.tool_results.get('index') or state.tool_results.get('search')
        if result and result['ok'] and not result['data']['products']:
            needs['search'] -= {'pricing', 'inventory'}
    elif any(t in intent for t in ('profile', '偏好')):
        needs['search'] = {'profile'}
    if any(t in intent for t in ('simulation', 'regress', '回归', '仿真')):
        needs['analysis'] = {'metrics', 'config', 'logs', 'quality'}
    if 'job' in intent or '作业' in intent:
        needs['operation'].add('job')
    if any(t in intent for t in ('store', 'storage', '保存')):
        needs['operation'].add('storage')
    from agent.evaluator.contracts import normalize
    successful = set(normalize(state.tool_results))
    return {role: needed - successful for role, needed in needs.items()}
