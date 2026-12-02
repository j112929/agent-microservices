"""Durable at-least-once SQL queue, shared by API and independent workers."""
import time
from uuid import uuid4

from sqlalchemy import Column, Float, Integer, MetaData, String, Table, Text, insert, select, update


class Queue:
    def __init__(self, engine, lease_seconds=15):
        self.engine, self.lease_seconds = engine, lease_seconds
        meta = MetaData()
        self.table = Table('execution_jobs', meta,
            Column('execution_id', String(36), primary_key=True), Column('owner', String(100), nullable=False),
            Column('status', String(20), nullable=False), Column('attempts', Integer, nullable=False),
            Column('available', Float, nullable=False), Column('lease', String(36)), Column('lease_until', Float, nullable=False))
        meta.create_all(engine)

    def insert(self, connection, state):
        connection.execute(insert(self.table).values(execution_id=state.execution_id, owner=state.user_id,
                           status='PENDING', attempts=0, available=time.time(), lease_until=0))

    def requeue(self, state, connection=None, allow_running=True):
        statement = (update(self.table).where(self.table.c.execution_id == state.execution_id)
                     .values(status='PENDING', available=time.time(), lease=None, lease_until=0))
        if not allow_running:
            statement = statement.where((self.table.c.status != 'RUNNING') | (self.table.c.lease_until < time.time()))
        if connection is not None:
            connection.execute(statement)
        else:
            with self.engine.begin() as c:
                c.execute(statement)

    def claim(self):
        now = time.time()
        with self.engine.begin() as c:
            candidates = c.execute(select(self.table).where(self.table.c.available <= now,
                (self.table.c.status == 'PENDING') | ((self.table.c.status == 'RUNNING') & (self.table.c.lease_until < now)))
                .order_by(self.table.c.available).limit(20)).mappings().all()
            for row in candidates:
                token = str(uuid4())
                changed = c.execute(update(self.table).where(self.table.c.execution_id == row['execution_id'],
                    self.table.c.status == row['status'], self.table.c.lease_until == row['lease_until'])
                    .values(status='RUNNING', lease=token, lease_until=now + self.lease_seconds, attempts=row['attempts'] + 1)).rowcount
                if changed == 1:
                    return {**dict(row), 'lease': token, 'attempts': row['attempts'] + 1}
        return None

    def renew(self, job):
        with self.engine.begin() as c:
            return c.execute(update(self.table).where(self.table.c.execution_id == job['execution_id'],
                self.table.c.lease == job['lease'], self.table.c.status == 'RUNNING', self.table.c.lease_until > time.time())
                .values(lease_until=time.time() + self.lease_seconds)).rowcount == 1

    def finish(self, job, retry=False):
        with self.engine.begin() as c:
            c.execute(update(self.table).where(self.table.c.execution_id == job['execution_id'], self.table.c.lease == job['lease'])
                .values(status='PENDING' if retry else 'DONE', lease=None, lease_until=0,
                        available=time.time() + min(30, 2 ** min(job['attempts'], 5))))
