# ADR 0002: Durable CAS state and at-least-once read execution

Status: accepted for the initial vertical slice

SQLAlchemy supports SQLite for local tests and PostgreSQL for Docker Compose.
Every checkpoint has a monotonic version. Updates require the expected version,
a worker-specific lease and an unexpired lease deadline. Cancellation increments
the version, invalidating in-flight writes. A 130-second lease exceeds the maximum
120-second execution deadline; a crashed worker's lease must expire before takeover.

Idempotency keys are scoped to the authenticated principal and a request hash.
Reusing a key for different content conflicts. Successful operation fingerprints
are checkpointed and reused. There is no exactly-once guarantee: a crash after a
remote operation but before checkpoint commit can replay the operation. The agent
is read-only initially. A future mutation must implement durable downstream
idempotency and an out-of-band approval flow; a model-provided flag is insufficient.

Recovery is explicit via the resume API, subject to the original absolute deadline.
Automatic recovery queues, lease heartbeats, database migrations and durable write
operation outboxes remain production work. Redis is provisioned for future shared
coordination; current correctness relies only on the database, not Redis locks.
