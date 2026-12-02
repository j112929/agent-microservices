"""Durable mock effects and reversible operations, serialized by stable operation key."""
import hashlib
import json
import os
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import Column, MetaData, String, Table, Text, create_engine, insert, select, update
from sqlalchemy.exc import IntegrityError
from services.models import OperationResponse


class Operations:
    def __init__(self, url=None):
        self.engine = create_engine(url or os.getenv('SERVICE_DATABASE_URL', 'sqlite:///service-effects.db'))
        meta = MetaData()
        self.table = Table('service_effects', meta, Column('key', String(64), primary_key=True),
                           Column('fingerprint', String(64)), Column('response', Text))
        self.reversals = Table('service_reversals', meta, Column('key', String(64), primary_key=True),
                              Column('fingerprint', String(64)), Column('response', Text))
        self.locks = Table('service_operation_locks', meta, Column('key', String(64), primary_key=True), Column('stamp', String(1)))
        meta.create_all(self.engine)

    def _identity(self, kind, body, key):
        if kind not in {'job', 'storage'} or not key or len(key) > 200:
            raise HTTPException(400, 'valid operation and idempotency key required')
        return (hashlib.sha256(json.dumps([kind, body.user_id, key]).encode()).hexdigest(),
                hashlib.sha256(body.model_dump_json().encode()).hexdigest())

    def _lock(self, connection, key):
        if self.engine.dialect.name == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert as upsert
        else:
            from sqlalchemy.dialects.sqlite import insert as upsert
        connection.execute(upsert(self.locks).values(key=key, stamp='1').on_conflict_do_nothing(index_elements=['key']))
        # A no-op write also serializes SQLite; PostgreSQL obtains the row lock.
        connection.execute(update(self.locks).where(self.locks.c.key == key).values(stamp='1'))

    def execute(self, kind, body, key):
        scoped, fingerprint = self._identity(kind, body, key)
        with self.engine.begin() as c:
            self._lock(c, scoped)
            undone = c.execute(select(self.reversals).where(self.reversals.c.key == scoped)).mappings().first()
            if undone:
                raise HTTPException(409, 'operation has been compensated; forward replay is blocked')
            existing = c.execute(select(self.table).where(self.table.c.key == scoped)).mappings().first()
            if existing:
                if existing['fingerprint'] != fingerprint:
                    raise HTTPException(409, 'idempotency key payload mismatch')
                return OperationResponse.model_validate_json(existing['response'])
            result = OperationResponse(operation_id=str(uuid4()), status='submitted' if kind == 'job' else 'stored', task=body.task)
            c.execute(insert(self.table).values(key=scoped, fingerprint=fingerprint, response=result.model_dump_json()))
        return result

    def compensate(self, kind, body, key):
        scoped, fingerprint = self._identity(kind, body, key)
        with self.engine.begin() as c:
            self._lock(c, scoped)
            existing = c.execute(select(self.reversals).where(self.reversals.c.key == scoped)).mappings().first()
            if existing:
                if existing['fingerprint'] != fingerprint:
                    raise HTTPException(409, 'compensation payload mismatch')
                return OperationResponse.model_validate_json(existing['response'])
            forward = c.execute(select(self.table).where(self.table.c.key == scoped)).mappings().first()
            if forward and forward['fingerprint'] != fingerprint:
                raise HTTPException(409, 'compensation does not match original operation')
            result = OperationResponse(operation_id=json.loads(forward['response'])['operation_id'] if forward else str(uuid4()),
                                       status='cancelled' if kind == 'job' else 'deleted', task=body.task)
            # A tombstone is recorded even if a timed-out forward request has not arrived yet.
            c.execute(insert(self.reversals).values(key=scoped, fingerprint=fingerprint, response=result.model_dump_json()))
        return result
