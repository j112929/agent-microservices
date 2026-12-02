"""Launch isolated JWT identities and exercise the real HTTP worker pipeline.
Requires PostgreSQL/Jaeger backends; uses offline planning unless LLM_PROVIDER is configured.
No private keys, bearer tokens or internal credentials are written to project files.
"""
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).resolve().parents[1]


def run():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    from gateway.auth import DEFAULT_PERMISSIONS
    env = {**os.environ, 'AUTH_MODE': 'jwt', 'JWT_PUBLIC_KEY': public,
           'JWT_ISSUER': 'https://acceptance.local', 'JWT_AUDIENCE': 'agent-api',
           'SERVICE_TOKEN': secrets.token_urlsafe(32), 'API_PERMISSIONS': DEFAULT_PERMISSIONS + ' operations:approve'}
    env.setdefault('DATABASE_URL', 'postgresql+psycopg://agent:local-development@127.0.0.1:5432/agent')
    def bearer(user, scope):
        return {'Authorization': 'Bearer ' + jwt.encode({'sub': user, 'scope': scope, 'iss': env['JWT_ISSUER'],
            'aud': env['JWT_AUDIENCE'], 'iat': int(time.time()), 'exp': int(time.time()) + 300}, key, algorithm='RS256')}
    user = 'acceptance-' + secrets.token_hex(4)
    requester, reviewer = bearer(user, DEFAULT_PERMISSIONS), bearer('reviewer', 'operations:approve')
    log_path = Path('/tmp/agent-acceptance.log')
    passed = False
    execution_id = None
    with log_path.open('w') as output:
        process = subprocess.Popen([sys.executable, 'infrastructure/local.py'], cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)
        try:
            with httpx.Client(base_url='http://127.0.0.1:3000', timeout=30) as client:
                for _ in range(100):
                    assert process.poll() is None, f'launcher failed; see {log_path}'
                    try:
                        if client.get('/health').status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(.1)
                else:
                    raise RuntimeError('gateway readiness timeout')
                assert client.get('/tools').status_code == 401
                assert client.get('/tools', headers=requester).status_code == 200
                body = {'intent': 'Find an available laptop under 1500 matching my saved profile preferences; investigate simulation regression from previous to latest; submit a job with task controlled simulation rerun; store an artifact with task regression report.',
                        'mode': 'SUPERVISOR', 'limits': {'max_steps': 30, 'max_tokens': 50000, 'deadline_seconds': 120}}
                r = client.post('/executions', json=body, headers={**requester, 'Idempotency-Key': user})
                r.raise_for_status()
                assert r.status_code == 202
                execution_id = r.json()['execution_id']
                approved = set()
                clarifications = 0
                for _ in range(180):
                    poll = client.get(f'/executions/{execution_id}', headers=requester)
                    poll.raise_for_status()
                    state = poll.json()
                    if state['status'] == 'WAITING_FOR_INPUT' and clarifications < 2:
                        answer = client.post(f'/executions/{execution_id}/input', headers=requester,
                            json={'intent': body['intent'] + ' Use the available profile service for preferences, current pricing and inventory for candidate IDs. Baseline previous, current latest. Use only the tools granted by server policy; all fixture task parameters are supplied.'})
                        answer.raise_for_status()
                        clarifications += 1
                    if state['status'] == 'WAITING_FOR_APPROVAL':
                        approval_id = state['approval_id']
                        if approval_id not in approved:
                            denied = client.post(f'/approvals/{approval_id}/decision', json={'approve': True}, headers=requester)
                            assert denied.status_code == 403
                            decision = client.post(f'/approvals/{approval_id}/decision', json={'approve': True}, headers=reviewer)
                            assert decision.status_code == 200, decision.text
                            approved.add(approval_id)
                    if state['status'] in {'COMPLETED', 'FAILED', 'CANCELLED'}:
                        break
                    time.sleep(.75)
                assert state['status'] == 'COMPLETED', state.get('final_response')
                assert approved, 'write operations must require at least one independent approval'
                assert state['final_response']['products'][0]['id'] == 'laptop-1'
                assert state['final_response']['confirmed']['change_percent'] == -10
                assert state['tool_results']['job']['data']['status'] == 'submitted'
                assert state['tool_results']['storage']['data']['status'] == 'stored'
                assert {h['delegated_to'] for h in state['execution_history'] if 'delegated_to' in h} == {'search', 'analysis', 'operation'}
                assert client.get(f'/executions/{execution_id}', headers=bearer('other', DEFAULT_PERMISSIONS)).status_code == 404
                again = client.post('/executions', json=body, headers={**requester, 'Idempotency-Key': user})
                assert again.json()['execution_id'] == execution_id
                memories = client.get('/memories', headers=requester).json()
                assert any(memory['source'] == execution_id for memory in memories)
                assert client.get('/memories', headers=bearer('other', DEFAULT_PERMISSIONS)).json() == []
                note = client.post('/memories', headers=requester, json={'kind': 'preference', 'text': 'Prefer lightweight laptops'})
                note.raise_for_status()
                assert client.delete('/memories/' + note.json()['id'], headers=requester).status_code == 204
                # A separate workflow exhausts its forward-step budget after a reviewed job
                # is committed. Recovery must cancel it via the real HTTP service.
                rollback = client.post('/executions', headers=requester,
                    json={'intent': 'submit job', 'mode': 'SUPERVISOR', 'limits': {'max_steps': 2, 'deadline_seconds': 120}})
                rollback.raise_for_status()
                rollback_id = rollback.json()['execution_id']
                rollback_approval = None
                for _ in range(120):
                    item = client.get('/executions/' + rollback_id, headers=requester)
                    item.raise_for_status()
                    recovery = item.json()
                    if recovery['status'] == 'WAITING_FOR_APPROVAL' and rollback_approval is None:
                        rollback_approval = recovery['approval_id']
                        proposal = client.get('/approvals/' + rollback_approval, headers=reviewer).json()
                        assert json.loads(proposal['action'])['compensate_on_failure']
                        decision = client.post('/approvals/' + rollback_approval + '/decision', headers=reviewer, json={'approve': True})
                        decision.raise_for_status()
                    if recovery['status'] == 'FAILED' and recovery.get('final_response', {}).get('recovery'):
                        break
                    time.sleep(.75)
                assert recovery['status'] == 'FAILED', recovery
                assert recovery['final_response']['recovery'][0]['status'] == 'COMPENSATED', recovery
                passed = True
                print(json.dumps({'status': 'passed', 'database': 'PostgreSQL', 'transport': 'real HTTP',
                    'authentication': 'RS256 JWT', 'roles': ['supervisor', 'search', 'analysis', 'operation'],
                    'memory_isolation': 'passed', 'approved_compensation': 'passed',
                    'approved_operations': len(approved), 'clarifications': clarifications, 'tool_calls': state['tool_calls'],
                    'planning_steps': state['current_step'], 'tokens': state['token_usage'],
                    'model': env.get('LLM_MODEL', 'mock'), 'execution_id': execution_id}, indent=2))
        finally:
            if not passed and execution_id:
                try:
                    httpx.post(f'http://127.0.0.1:3000/executions/{execution_id}/cancel', headers=requester, timeout=5)
                except httpx.HTTPError:
                    pass
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == '__main__':
    run()
