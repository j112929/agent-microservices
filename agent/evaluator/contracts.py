"""Server-owned equivalent sources and reusable domain consistency checks."""
import math

ALIASES = {'index': 'search', 'metrics_archive': 'metrics', 'logs_archive': 'logs', 'pricing_cache': 'pricing'}


def normalize(results):
    evidence = {name: value['data'] for name, value in results.items() if value['ok']}
    for alias, canonical in ALIASES.items():
        if canonical not in evidence and alias in evidence:
            evidence[canonical] = evidence[alias]
    return evidence


def consistency(evidence):
    """Return (outcome string, explanation); missing evidence is handled by domain evaluators."""
    if evidence.get('quality', {}).get('findings', {}).get('valid') is False:
        return 'CONFLICTING_EVIDENCE', 'Data quality check failed; regression attribution is unreliable.'
    metrics = evidence.get('metrics', {}).get('findings')
    if metrics:
        baseline, current, change = (metrics.get(key) for key in ('baseline_score', 'current_score', 'change_percent'))
        if any(not isinstance(value, (float, int)) or isinstance(value, bool) or not math.isfinite(value) for value in (baseline, current, change)) or baseline <= 0:
            return 'INVALID_RESULT', 'Metrics require finite scores, a positive baseline and a numeric change.'
        actual = 100 * (current - baseline) / baseline
        if not math.isclose(actual, change, abs_tol=.01):
            return 'CONFLICTING_EVIDENCE', 'Reported regression does not match the baseline/current scores.'
    runs = {(value['findings'].get('baseline'), value['findings'].get('current'))
            for name, value in evidence.items() if name in {'metrics', 'config', 'logs', 'quality'} and 'findings' in value}
    if len(runs) > 1:
        return 'CONFLICTING_EVIDENCE', 'Evidence refers to different baseline/current runs.'
    for name, expected in (('job', {'submitted', 'running', 'completed'}), ('storage', {'stored'})):
        if name in evidence:
            value = evidence[name]
            if value.get('status') not in expected or not isinstance(value.get('operation_id'), str) or not value['operation_id']:
                return 'INVALID_RESULT', f'{name} did not acknowledge a valid successful operation.'
    if 'config' in evidence and not isinstance(evidence['config'].get('findings', {}).get('changed'), dict):
        return 'INVALID_RESULT', 'Configuration comparison must contain a changed-fields mapping.'
    if 'search' in evidence:
        products = evidence['search'].get('products', [])
        ids = [item['id'] for item in products]
        if len(ids) != len(set(ids)):
            return 'INVALID_RESULT', 'Product identifiers must be unique.'
    for value in evidence.get('pricing', {}).get('prices', {}).values():
        if not isinstance(value, (float, int)) or isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            return 'INVALID_RESULT', 'Prices must be finite and positive.'
    return None


def compare_sources(results):
    for alias, canonical in ALIASES.items():
        original, backup = results.get(canonical), results.get(alias)
        if original and backup and original['ok'] and backup['ok']:
            a, b = dict(original['data']), dict(backup['data'])
            a.pop('source', None)
            b.pop('source', None)
            if a != b:
                return 'CONFLICTING_EVIDENCE', f'{canonical} and its alternate source disagree.'
    return None
