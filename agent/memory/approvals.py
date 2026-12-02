import hashlib
import json
import time
from uuid import uuid4

from sqlalchemy import Column, Float, MetaData, String, Table, Text, insert, select, update
from agent.memory.store import Conflict


def digest(action):
    return hashlib.sha256(json.dumps(action.model_dump(), sort_keys=True).encode()).hexdigest()


class Approvals:
    def __init__(self, engine):
        self.engine = engine
        meta = MetaData()
        self.table = Table('operation_approvals', meta,
            Column('id', String(36), primary_key=True), Column('execution_id', String(36), nullable=False),
            Column('owner', String(100), nullable=False), Column('fingerprint', String(64), nullable=False),
            Column('action', Text, nullable=False), Column('status', String(20), nullable=False),
            Column('approver', String(100)), Column('expires', Float, nullable=False))
        meta.create_all(engine)

    def request(self, state, action):
        approval_id = str(uuid4())
        with self.engine.begin() as c:
            c.execute(insert(self.table).values(id=approval_id, execution_id=state.execution_id, owner=state.user_id,
                fingerprint=digest(action), action=action.model_dump_json(), status='PENDING', expires=state.deadline.timestamp()))
        return approval_id

    def get(self, approval_id):
        with self.engine.connect() as c:
            row = c.execute(select(self.table).where(self.table.c.id == approval_id)).mappings().first()
        if row is None:
            raise KeyError(approval_id)
        return dict(row)

    def decide(self, approval_id, approver, approve, connection=None):
        row = self.get(approval_id)
        if row['owner'] == approver:
            raise PermissionError('requester cannot approve their own operation')
        statement = update(self.table).where(self.table.c.id == approval_id, self.table.c.status == 'PENDING',
                    self.table.c.expires > time.time()).values(status='APPROVED' if approve else 'REJECTED', approver=approver)
        if connection is not None:
            changed = connection.execute(statement).rowcount
        else:
            with self.engine.begin() as c:
                changed = c.execute(statement).rowcount
        if changed != 1:
            raise Conflict('approval already decided or expired')
        return {**row, "status": "APPROVED" if approve else "REJECTED", "approver": approver}

    def valid(self, approval_id, state, action, recovery=False):
        try:
            row = self.get(approval_id)
        except KeyError:
            return False
        return (row['status'] == 'APPROVED' and row['execution_id'] == state.execution_id
                and row['owner'] == state.user_id and (row['fingerprint'] == digest(action) or
                    (not action.compensate_on_failure and row['fingerprint'] == hashlib.sha256(json.dumps(
                        {key: value for key, value in action.model_dump().items() if key != 'compensate_on_failure'}, sort_keys=True).encode()).hexdigest()))
                and (row['expires'] > time.time() or (recovery and action.compensate_on_failure)))
