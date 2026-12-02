"""Owner-scoped, expiring memory. Historical context is never current business evidence."""
import json
import math
import re
import time
from uuid import uuid4, uuid5, NAMESPACE_URL

from sqlalchemy import Column, Float, Index, Integer, MetaData, String, Table, Text, delete, insert, select, update
from tools.registry.core import Principal

SECRET = re.compile(r'(?:gsk_|sk-proj-)[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9._-]{16,}', re.I)


def clean(text):
    return SECRET.sub('[REDACTED]', text)


class LongTermMemory:
    def __init__(self, engine):
        self.engine = engine
        meta = MetaData()
        self.table = Table('long_term_memories', meta,
            Column('id', String(36), primary_key=True), Column('owner', String(100), nullable=False),
            Column('kind', String(30), nullable=False), Column('content', Text, nullable=False),
            Column('source', String(100), nullable=False), Column('permissions', Text, nullable=False),
            Column('version', Integer, nullable=False), Column('created', Float, nullable=False),
            Column('expires', Float, nullable=False))
        self.tombstones = Table('forgotten_memories', meta, Column('id', String(36), primary_key=True),
                                Column('owner', String(100), nullable=False), Column('forgotten', Float, nullable=False))
        self.locks = Table('memory_owner_locks', meta, Column('owner', String(100), primary_key=True), Column('stamp', String(1)))
        Index('ix_memories_owner_expires', self.table.c.owner, self.table.c.expires)
        meta.create_all(engine)

    def create(self, principal, kind, text, ttl_seconds=2592000):
        if kind not in {'note', 'preference'} or not text.strip() or len(text) > 2000 or not 1 <= ttl_seconds <= 31536000:
            raise ValueError('invalid memory')
        row = dict(id=str(uuid4()), owner=principal.user_id, kind=kind, content=clean(text), source='user',
                   permissions='[]', version=1, created=time.time(), expires=time.time() + ttl_seconds)
        with self.engine.begin() as c:
            c.execute(insert(self.table).values(**row))
        return self.public(row)

    @staticmethod
    def public(row):
        return {key: row[key] for key in ('id', 'kind', 'content', 'source', 'version', 'created', 'expires')}

    def recall(self, principal, query='', limit=5, max_bytes=8000):
        terms = set(re.findall(r'\w+', query.lower()))
        with self.engine.connect() as c:
            rows = c.execute(select(self.table).where(self.table.c.owner == principal.user_id,
                self.table.c.expires > time.time()).order_by(self.table.c.created.desc()).limit(1000)).mappings().all()
        allowed = [row for row in rows if frozenset(json.loads(row['permissions'])) <= principal.permissions]
        def score(row):
            words = set(re.findall(r'\w+', row['content'].lower()))
            return (len(terms & words), row['kind'] == 'preference', row['created'])
        result, size = [], 0
        for row in sorted(allowed, key=score, reverse=True):
            item = self.public(row)
            cost = len(json.dumps(item, ensure_ascii=False).encode())
            if size + cost > max_bytes:
                continue
            result.append(item)
            size += cost
            if len(result) >= limit:
                break
        from observability.instrumentation import MEMORY_RECALLS
        MEMORY_RECALLS.labels("found" if result else "empty").inc()
        return result

    def revise(self, principal, memory_id, version, text, ttl_seconds=2592000):
        from agent.memory.store import Conflict
        if not text.strip() or len(text) > 2000 or not 1 <= ttl_seconds <= 31536000:
            raise ValueError('invalid memory')
        with self.engine.begin() as c:
            row = c.execute(select(self.table).where(self.table.c.id == memory_id,
                self.table.c.owner == principal.user_id, self.table.c.source == 'user', self.table.c.expires > time.time())).mappings().first()
            if row is None:
                raise KeyError(memory_id)
            if c.execute(update(self.table).where(self.table.c.id == memory_id, self.table.c.version == version)
                .values(content=clean(text), version=version + 1, expires=time.time() + ttl_seconds)).rowcount != 1:
                raise Conflict('memory version changed')
            return self.public({**row, 'content': clean(text), 'version': version + 1, 'expires': time.time() + ttl_seconds})

    def _upsert(self):
        if self.engine.dialect.name == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert as upsert
        else:
            from sqlalchemy.dialects.sqlite import insert as upsert
        return upsert

    def _lock(self, connection, owner):
        connection.execute(self._upsert()(self.locks).values(owner=owner, stamp='1').on_conflict_do_nothing(index_elements=['owner']))
        connection.execute(update(self.locks).where(self.locks.c.owner == owner).values(stamp='1'))

    def forget(self, principal, memory_id, expired_only=False):
        with self.engine.begin() as c:
            self._lock(c, principal.user_id)
            statement = delete(self.table).where(self.table.c.id == memory_id, self.table.c.owner == principal.user_id)
            if expired_only:
                statement = statement.where(self.table.c.expires <= time.time())
            changed = c.execute(statement).rowcount
            if changed:
                c.execute(self._upsert()(self.tombstones).values(id=memory_id, owner=principal.user_id,
                    forgotten=time.time()).on_conflict_do_nothing(index_elements=['id']))
            return changed == 1

    def purge(self):
        with self.engine.connect() as c:
            rows = c.execute(select(self.table.c.id, self.table.c.owner).where(self.table.c.expires <= time.time()).limit(200)).all()
        return sum(self.forget(Principal(owner), memory_id, expired_only=True) for memory_id, owner in rows)

    def record_success(self, state, connection):
        """Atomic with COMPLETED checkpoint; stable IDs prevent replay duplicates."""
        if not state.remember or state.status != 'COMPLETED':
            return
        self._lock(connection, state.user_id)
        episode = {'execution_id': state.execution_id,
                   'successful_tools': sorted(name for name, result in state.tool_results.items() if result['ok']),
                   'outcome': 'SATISFIED'}
        from agent.evaluator.contracts import normalize
        evidence = normalize(state.tool_results)
        metrics = evidence.get('metrics', {}).get('findings', {})
        change = metrics.get('change_percent')
        if isinstance(change, (float, int)) and not isinstance(change, bool) and math.isfinite(change):
            episode['historical_regression'] = {'change_percent': change,
                'baseline': str(metrics.get('baseline', ''))[:100], 'current': str(metrics.get('current', ''))[:100],
                'observed_configuration_fields': [str(key)[:80] for key in evidence.get('config', {}).get('findings', {}).get('changed', {})][:20]}
        entries = [('episode', json.dumps(episode), state.execution_permissions or [])]
        profile = state.tool_results.get('profile')
        if profile and profile['ok']:
            preferences = profile['data'].get('preferences', [])
            if all(isinstance(tag, str) and len(tag) <= 80 for tag in preferences) and len(preferences) <= 20:
                entries.append(('preference', json.dumps({'preferences': preferences}), ['profile:read']))
        for kind, content, permissions in entries:
            row = dict(id=str(uuid5(NAMESPACE_URL, json.dumps([state.user_id, state.execution_id, kind]))),
                       owner=state.user_id, kind=kind, content=clean(content), source=state.execution_id,
                       permissions=json.dumps(permissions), version=1, created=time.time(), expires=time.time() + 2592000)
            forgotten = connection.execute(select(self.tombstones.c.id).where(self.tombstones.c.id == row['id'])).first()
            if not forgotten:
                connection.execute(self._upsert()(self.table).values(**row).on_conflict_do_nothing(index_elements=['id']))
