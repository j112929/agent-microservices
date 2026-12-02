from enum import StrEnum
from agent.evaluator.contracts import normalize, consistency, compare_sources


class Outcome(StrEnum):
    SATISFIED = 'SATISFIED'
    INSUFFICIENT_INFORMATION = 'INSUFFICIENT_INFORMATION'
    INVALID_RESULT = 'INVALID_RESULT'
    CONFLICTING_EVIDENCE = 'CONFLICTING_EVIDENCE'
    POLICY_VIOLATION = 'POLICY_VIOLATION'


def evaluate(state):
    """Aggregate evidence across domains without promoting model prose to facts."""
    results = state.tool_results
    evidence = normalize(results)
    errors = {name: r['error'] for name, r in results.items() if not r['ok']}
    response = {'evidence': evidence, 'uncertainties': [f'{n}: {e}' for n, e in errors.items()]}
    invalid = compare_sources(results) or consistency(evidence)
    if invalid:
        response['uncertainties'].append(invalid[1])
        return Outcome(invalid[0]), response
    intent = state.user_intent.lower()
    missing = set()
    recognized = False
    if any(t in intent for t in ('regress', 'simulation', '回归', '仿真')):
        recognized = True
        required = {'metrics', 'config', 'logs', 'quality'}
        missing |= required - evidence.keys()
        if required <= evidence.keys():
            m = evidence['metrics']['findings']
            if not evidence['quality']['findings'].get('valid'):
                response['uncertainties'].append('Data quality check failed; regression attribution is unreliable.')
                return Outcome.CONFLICTING_EVIDENCE, response
            response['confirmed'] = {'change_percent': m['change_percent'], 'configuration_changes': evidence['config']['findings']['changed']}
            changed = evidence['config']['findings']['changed']
            response['hypotheses'] = [{'statement': f'Configuration change in {name} may contribute to the regression; a controlled rerun is required.',
                                      'sources': ['metrics', 'config', 'logs'], 'confirmed': False} for name in changed]
            if not changed:
                response['uncertainties'].append('No configuration change explains the regression; further investigation is required.')
    if any(t in intent for t in ('laptop', 'product', '笔记本', '商品')):
        recognized = True
        required = {'profile', 'search'}
        products = evidence.get('search', {}).get('products', [])
        if products:
            required |= {'pricing', 'inventory'}
        missing |= required - evidence.keys()
        if required <= evidence.keys():
            prices, available = evidence.get('pricing', {}).get('prices', {}), evidence.get('inventory', {}).get('available', {})
            if any(p['id'] not in prices or p['id'] not in available for p in products):
                response['uncertainties'].append('Pricing or availability evidence is missing for some products.')
                return Outcome.INSUFFICIENT_INFORMATION, response
            selected = [dict(p, price=prices[p['id']]) for p in products if available[p['id']] and prices[p['id']] <= state.max_price]
            preferences = set(evidence['profile']['preferences'])
            selected.sort(key=lambda p: -len(preferences & set(p['tags'])))
            response['products'] = selected
    for tool, words in (('job', ('job', '作业')), ('storage', ('store', 'storage', '保存')), ('profile', ('profile', '偏好'))):
        if any(word in intent for word in words):
            recognized = True
            missing |= {tool} - evidence.keys()
    if not recognized:
        response['uncertainties'].append('Intent is outside the supported evidence domains; clarification required.')
        return Outcome.INSUFFICIENT_INFORMATION, response
    if missing:
        response['uncertainties'].append('Missing evidence: ' + ', '.join(sorted(missing)))
        return Outcome.INSUFFICIENT_INFORMATION, response
    return Outcome.SATISFIED, response
