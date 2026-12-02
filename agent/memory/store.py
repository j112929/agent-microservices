import hashlib
import json
import time
from uuid import uuid4

from sqlalchemy import Column, Float, Integer, MetaData, String, Table, Text, create_engine, insert, select, update
from sqlalchemy.exc import IntegrityError

from agent.runtime.models import State


class Conflict(Exception):
    pass


class StateStore:
    """CAS checkpoints plus bounded worker leases. SQLite locally, PostgreSQL in Compose."""
    def __init__(self, url="sqlite:///executions.db", lease_seconds=15):
        self.lease_seconds = lease_seconds
        self.engine = create_engine(url, **({"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {}))
        meta = MetaData()
        self.table = Table("executions", meta,
            Column("id", String(36), primary_key=True), Column("owner", String(100), nullable=False),
            Column("key", String(64), unique=True, nullable=False), Column("fingerprint", String(64)),
            Column("version", Integer, nullable=False), Column("body", Text, nullable=False),
            Column("lease", String(36)), Column("lease_until", Float, default=0))
        meta.create_all(self.engine)
        from agent.runtime.queue import Queue
        self.queue = Queue(self.engine, lease_seconds)
        from agent.memory.long_term import LongTermMemory
        self.memory = LongTermMemory(self.engine)
        from agent.runtime.saga import Saga
        self.saga = Saga(self.engine)

    def create(self, state, key, request):
        scoped_key = hashlib.sha256(json.dumps([state.user_id, key or str(uuid4())]).encode()).hexdigest()
        fingerprint = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        if key:
            # Preserve pre-upgrade keys only when the stored owner also matches.
            legacy = hashlib.sha256(f"{state.user_id}:{key}".encode()).hexdigest()
            with self.engine.connect() as c:
                old = c.execute(select(self.table).where(self.table.c.key == legacy,
                    self.table.c.owner == state.user_id)).mappings().first()
            if old:
                if old['fingerprint'] != fingerprint:
                    raise Conflict('idempotency key reused with different request')
                return State.model_validate_json(old['body'])
        try:
            with self.engine.begin() as c:
                c.execute(insert(self.table).values(id=state.execution_id, owner=state.user_id, key=scoped_key,
                          fingerprint=fingerprint, version=0, body=state.model_dump_json(), lease_until=0))
                if state.background:
                    self.queue.insert(c, state)
            return state
        except IntegrityError:
            with self.engine.connect() as c:
                row = c.execute(select(self.table).where(self.table.c.key == scoped_key)).mappings().one()
                if row["fingerprint"] != fingerprint:
                    raise Conflict("idempotency key reused with different request")
                return State.model_validate_json(row["body"])

    def get(self, execution_id, owner):
        with self.engine.connect() as c:
            row = c.execute(select(self.table).where(self.table.c.id == execution_id, self.table.c.owner == owner)).mappings().first()
            if row is None:
                raise KeyError(execution_id)
            return State.model_validate_json(row["body"])

    def acquire(self, state):
        lease = str(uuid4())
        with self.engine.begin() as c:
            changed = c.execute(update(self.table).where(self.table.c.id == state.execution_id,
                self.table.c.version == state.state_version, self.table.c.lease_until < time.time())
                .values(lease=lease, lease_until=time.time() + self.lease_seconds)).rowcount
            if changed != 1:
                raise Conflict("execution already running or state changed")
        return lease

    def save(self, state, lease, connection=None):
        old = state.state_version
        snapshot = state.model_copy(update={"state_version": old + 1})
        statement = (update(self.table).where(self.table.c.id == state.execution_id,
            self.table.c.version == old, self.table.c.lease == lease, self.table.c.lease_until > time.time())
            .values(body=snapshot.model_dump_json(), version=old + 1))
        if connection is not None:
            changed = connection.execute(statement).rowcount
            if changed == 1:
                self.memory.record_success(snapshot, connection)
        else:
            with self.engine.begin() as c:
                changed = c.execute(statement).rowcount
                if changed == 1:
                    self.memory.record_success(snapshot, c)
        if changed != 1:
            raise Conflict("checkpoint changed or lease expired")
        state.state_version = old + 1

    def release(self, state, lease):
        with self.engine.begin() as c:
            c.execute(update(self.table).where(self.table.c.id == state.execution_id, self.table.c.lease == lease)
                      .values(lease=None, lease_until=0))

    def cancel(self, execution_id, owner):
        state = self.get(execution_id, owner)
        if state.status in {"COMPLETED", "FAILED", "CANCELLED"}:
            return state
        old = state.state_version
        state.status = "CANCELLED"
        state.state_version += 1
        with self.engine.begin() as c:
            if c.execute(update(self.table).where(self.table.c.id == execution_id, self.table.c.version == old)
                         .values(version=state.state_version, body=state.model_dump_json())).rowcount != 1:
                raise Conflict("state changed; retry cancellation")
        return state

    def renew(self, state, lease):
        with self.engine.begin() as c:
            changed = c.execute(update(self.table).where(self.table.c.id == state.execution_id,
                self.table.c.lease == lease, self.table.c.lease_until > time.time())
                .values(lease_until=time.time() + self.lease_seconds)).rowcount
            if changed != 1:
                raise Conflict("execution lease lost")
