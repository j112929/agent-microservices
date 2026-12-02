"""Durable idempotent mock job submission and artifact storage."""
import hashlib
import json
import os
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import Column, MetaData, String, Table, Text, create_engine, insert, select
from sqlalchemy.exc import IntegrityError
from services.models import OperationResponse


class Operations:
    def __init__(self, url=None):
        self.engine = create_engine(url or os.getenv('SERVICE_DATABASE_URL', 'sqlite:///service-effects.db'))
        meta = MetaData()
        self.table = Table('service_effects', meta, Column('key', String(64), primary_key=True),
                           Column('fingerprint', String(64)), Column('response', Text))
        meta.create_all(self.engine)

    def execute(self, kind, body, key):
        if not key or len(key) > 200:
            raise HTTPException(400, 'idempotency key required')
        scoped = hashlib.sha256(json.dumps([kind, body.user_id, key]).encode()).hexdigest()
        fingerprint = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        result = OperationResponse(operation_id=str(uuid4()), status='submitted' if kind == 'job' else 'stored', task=body.task)
        try:
            with self.engine.begin() as c:
                c.execute(insert(self.table).values(key=scoped, fingerprint=fingerprint, response=result.model_dump_json()))
        except IntegrityError:
            with self.engine.connect() as c:
                row = c.execute(select(self.table).where(self.table.c.key == scoped)).mappings().one()
            if row['fingerprint'] != fingerprint:
                raise HTTPException(409, 'idempotency key payload mismatch') from None
            return OperationResponse.model_validate_json(row['response'])
        return result
