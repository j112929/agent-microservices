"""Durable, narrowly authorized compensation. Never advertises distributed atomicity."""
import asyncio
import json
import time
from uuid import uuid4

from sqlalchemy import Column, Float, Integer, MetaData, String, Table, Text, insert, select, update
from agent.runtime.models import Action
from observability.instrumentation import COMPENSATIONS

ACTIVE = {'PLANNED', 'APPLIED', 'UNDO_PENDING'}


class Saga:
    def __init__(self, engine):
        self.engine = engine
        meta = MetaData()
        self.table = Table('saga_operations', meta, Column('key', String(120), primary_key=True),
            Column('execution_id', String(36), nullable=False), Column('owner', String(100), nullable=False),
            Column('sequence', Integer), Column('tool', String(64)), Column('parameters', Text),
            Column('action', Text), Column('approval_id', String(36)), Column('status', String(30)),
            Column('attempts', Integer, nullable=False), Column('recover_until', Float, nullable=False),
            Column('reason', String(100)), Column('result', Text), Column('recovery_token', String(36)))
        meta.create_all(engine)

    def intent(self, state, action, call, key):
        if self.engine.dialect.name == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert as upsert
        else:
            from sqlalchemy.dialects.sqlite import insert as upsert
        with self.engine.begin() as c:
            c.execute(upsert(self.table).values(key=key, execution_id=state.execution_id, owner=state.user_id,
                sequence=state.tool_calls, tool=call.name, parameters=json.dumps(call.parameters), action=action.model_dump_json(),
                approval_id=state.approval_id, status='PLANNED', attempts=0, recover_until=0).on_conflict_do_nothing(index_elements=['key']))

    def applied(self, key, result):
        with self.engine.begin() as c:
            c.execute(update(self.table).where(self.table.c.key == key, self.table.c.status == 'PLANNED')
                      .values(status='APPLIED', result=json.dumps(result)))

    def rows(self, state):
        with self.engine.connect() as c:
            return [dict(row) for row in c.execute(select(self.table).where(self.table.c.execution_id == state.execution_id,
                    self.table.c.owner == state.user_id).order_by(self.table.c.sequence.desc(), self.table.c.key.desc())).mappings()]

    def recovering(self, state):
        return any(row['recover_until'] > 0 for row in self.rows(state))

    def retryable(self, state):
        return any(row['status'] == 'UNDO_PENDING' and row['attempts'] < 3 and row['recover_until'] > time.time() for row in self.rows(state))

    def begin(self, state, reason):
        with self.engine.begin() as c:
            c.execute(update(self.table).where(self.table.c.execution_id == state.execution_id,
                self.table.c.owner == state.user_id, self.table.c.status.in_(('PLANNED', 'APPLIED')), self.table.c.recover_until == 0)
                .values(status='UNDO_PENDING', recover_until=time.time() + 10, reason=reason[:100]))

    async def settle(self, state, gateway, principal, approvals):
        rows = self.rows(state)
        for row in rows:
            if row['status'] != 'UNDO_PENDING':
                continue
            remaining = row['recover_until'] - time.time()
            action = Action.model_validate_json(row['action'])
            if row['attempts'] >= 3 or remaining <= 0:
                self._finish(row, 'MANUAL_REQUIRED', {'error': 'RECOVERY_LIMIT_EXHAUSTED'})
                continue
            # Persist attempt before dispatch; replay uses the original stable operation key.
            token = str(uuid4())
            with self.engine.begin() as c:
                claimed = c.execute(update(self.table).where(self.table.c.key == row['key'], self.table.c.status == 'UNDO_PENDING',
                    self.table.c.attempts == row['attempts']).values(attempts=row['attempts'] + 1, recovery_token=token)).rowcount
            if claimed != 1:
                continue
            row['recovery_token'] = token
            try:
                async with asyncio.timeout(remaining):
                    result = await gateway.invoke(row['tool'], json.loads(row['parameters']), principal, row['key'],
                        approval_check=lambda: approvals.valid(row['approval_id'], state, action, recovery=True), _compensation=True)
                self._finish(row, 'COMPENSATED' if result.ok else ('UNDO_PENDING' if result.retryable else 'MANUAL_REQUIRED'), result.model_dump())
            except TimeoutError:
                self._finish(row, 'MANUAL_REQUIRED', {'error': 'RECOVERY_DEADLINE_EXCEEDED'})

    def _finish(self, row, status, result):
        with self.engine.begin() as c:
            changed = c.execute(update(self.table).where(self.table.c.key == row['key'], self.table.c.status == 'UNDO_PENDING',
                self.table.c.recovery_token == row.get('recovery_token')).values(status=status, result=json.dumps(result))).rowcount
        if changed:
            COMPENSATIONS.labels(status).inc()

    def report(self, state):
        rows = self.rows(state)
        return [{'tool': row['tool'], 'status': row['status'], 'attempts': row['attempts'], 'reason': row['reason']} for row in rows]
