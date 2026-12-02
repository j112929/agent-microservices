import time
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from agent.memory.store import StateStore
from gateway.app import create_app
from gateway.auth import Authentication, DEFAULT_PERMISSIONS
from services.operations import Operations
from services.models import OperationRequest


@pytest.fixture
def identity(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    monkeypatch.setenv('SERVICE_TOKEN', 'integration-service-credential')
    monkeypatch.setenv('AUTH_MODE', 'jwt')
    monkeypatch.setenv('JWT_PUBLIC_KEY', public)
    monkeypatch.setenv('JWT_ISSUER', 'https://issuer.example')
    monkeypatch.setenv('JWT_AUDIENCE', 'agent-api')
    monkeypatch.setenv('API_PERMISSIONS', DEFAULT_PERMISSIONS + ' operations:approve')
    def token(subject='alice', scope=DEFAULT_PERMISSIONS, **overrides):
        claims = {'sub': subject, 'scope': scope, 'iss': 'https://issuer.example', 'aud': 'agent-api',
                  'iat': int(time.time()), 'exp': int(time.time()) + 300, **overrides}
        return jwt.encode(claims, key, algorithm='RS256')
    return token


def test_jwt_validation_and_server_permission_cap(identity):
    auth = Authentication()
    assert auth.authenticate('Bearer ' + identity(scope='search:read admin:root')).permissions == {'search:read'}
    for token in (identity(exp=1), identity(aud='wrong'), identity(iss='wrong')):
        from fastapi import HTTPException
        with pytest.raises(HTTPException):
            auth.authenticate('Bearer ' + token)
    forged = jwt.encode({'sub': 'alice'}, 'attacker-key-at-least-32-bytes-long', algorithm='HS256')
    with pytest.raises(Exception):
        auth.authenticate('Bearer ' + forged)


async def test_approval_is_separate_identity_and_exact_action_bound(stack, tmp_path, identity):
    gateway, _ = stack
    store = StateStore(f'sqlite:///{tmp_path}/approval.db')
    app = create_app(tool_gateway=gateway, store=store)
    alice = {'Authorization': 'Bearer ' + identity()}
    reviewer = {'Authorization': 'Bearer ' + identity('reviewer', 'operations:approve')}
    self_approve = {'Authorization': 'Bearer ' + identity('alice', DEFAULT_PERMISSIONS + ' operations:approve')}
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://api') as client:
            response = await client.post('/execute', json={'intent': 'submit job', 'mode': 'SUPERVISOR', 'limits': {'deadline_seconds': 120}}, headers=alice)
            assert response.status_code == 200, response.text
            state = response.json()
            assert state['status'] == 'WAITING_FOR_APPROVAL', state
            approval_id = state['approval_id']
            assert not state['tool_results']
            assert (await client.post(f'/approvals/{approval_id}/decision', json={'approve': True}, headers=alice)).status_code == 403
            assert (await client.post(f'/approvals/{approval_id}/decision', json={'approve': True}, headers=self_approve)).status_code == 403
            bob = {'Authorization': 'Bearer ' + identity('bob')}
            assert (await client.get('/executions/' + state['execution_id'], headers=bob)).status_code == 404
            approved = await client.post(f'/approvals/{approval_id}/decision', json={'approve': True}, headers=reviewer)
            assert approved.status_code == 200, approved.text
            assert approved.json()['status'] == 'COMPLETED', approved.text
            assert approved.json()['tool_results']['job']['data']['status'] == 'submitted'
            assert (await client.post(f'/approvals/{approval_id}/decision', json={'approve': True}, headers=reviewer)).status_code == 409
            # Approval cannot authorize different arguments or a different execution.
            saved = store.get(state['execution_id'], 'alice')
            from agent.runtime.models import Action
            altered = Action(type='CALL_TOOL', calls=[{'name': 'job', 'parameters': {'user_id': 'alice', 'task': 'different'}}])
            assert not app.state.runtime.approvals.valid(approval_id, saved, altered)


async def test_background_rejection_and_cancel_do_not_write(stack, tmp_path, identity):
    from agent.runtime.worker import Worker
    gateway, principal = stack
    store = StateStore(f'sqlite:///{tmp_path}/reject.db')
    app = create_app(tool_gateway=gateway, store=store)
    async with app.router.lifespan_context(app):
        worker = Worker(app.state.runtime, principal.permissions)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://api') as client:
            headers = {'Authorization': 'Bearer ' + identity()}
            reviewer = {'Authorization': 'Bearer ' + identity('reviewer', 'operations:approve')}
            result = await client.post('/executions', json={'intent': 'submit job', 'mode': 'SUPERVISOR'}, headers=headers)
            execution_id = result.json()['execution_id']
            await worker.run_once()
            state = store.get(execution_id, 'alice')
            assert state.status == 'WAITING_FOR_APPROVAL'
            r = await client.post(f'/approvals/{state.approval_id}/decision', json={'approve': False}, headers=reviewer)
            assert r.json()['status'] == 'FAILED'
            assert not store.get(execution_id, 'alice').tool_results


def test_downstream_idempotency_survives_restart(tmp_path):
    url = f'sqlite:///{tmp_path}/effects.db'
    body = OperationRequest(user_id='alice', task='rerun simulation')
    first = Operations(url).execute('job', body, 'stable-key')
    second = Operations(url).execute('job', body, 'stable-key')
    assert first.operation_id == second.operation_id
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        Operations(url).execute('job', OperationRequest(user_id='alice', task='changed'), 'stable-key')
    assert error.value.status_code == 409


def test_idempotency_namespaces_are_unambiguous_across_subjects(tmp_path):
    from agent.runtime.models import ExecutionRequest, State
    store = StateStore(f'sqlite:///{tmp_path}/subjects.db')
    request = ExecutionRequest(intent='profile')
    first = store.create(State.new(request, 'a:b'), 'c', request.model_dump())
    second = store.create(State.new(request, 'a'), 'b:c', request.model_dump())
    assert first.execution_id != second.execution_id
    operations = Operations(f'sqlite:///{tmp_path}/scoped-effects.db')
    a = operations.execute('job', OperationRequest(user_id='a:b', task='same'), 'c')
    b = operations.execute('job', OperationRequest(user_id='a', task='same'), 'b:c')
    assert a.operation_id != b.operation_id


def test_legacy_idempotency_lookup_requires_exact_owner(tmp_path):
    import hashlib
    from sqlalchemy import update
    from agent.runtime.models import ExecutionRequest, State
    store = StateStore(f'sqlite:///{tmp_path}/legacy.db')
    request = ExecutionRequest(intent='profile')
    original = store.create(State.new(request, 'a:b'), 'c', request.model_dump())
    old_key = hashlib.sha256(b'a:b:c').hexdigest()
    with store.engine.begin() as connection:
        connection.execute(update(store.table).where(store.table.c.id == original.execution_id).values(key=old_key))
    same = store.create(State.new(request, 'a:b'), 'c', request.model_dump())
    assert same.execution_id == original.execution_id
    other = store.create(State.new(request, 'a'), 'b:c', request.model_dump())
    assert other.execution_id != original.execution_id
