# Agent-Oriented Microservices

Python 3.12 framework with a probabilistic control plane and deterministic HTTP
services. Supports bounded single-agent execution, durable asynchronous workflows,
and Supervisor → Search / Analysis / Operation specialist delegation. Evidence,
policy, permissions and budgets remain under deterministic control.

Business services and the default planner use mock fixtures. A real OpenAI-compatible
planner and optional model judge are implemented; configure a provider to enable
external inference. See [validation](docs/VALIDATION.md) and [progress](PLAN.md).

## Start

```bash
cp .env.example .env
docker compose up --build -d
curl http://localhost:3000/health
```

Gateway and OpenAPI docs: `http://localhost:3000/docs`. Jaeger: `http://localhost:16686`.
Prometheus: `http://localhost:9090`. A bootstrap service prepares database tables
before gateway, worker and mutation services start. PostgreSQL and job/artifact
records persist in the `state` volume. Internal services have no published ports.
Change demo credentials before exposing the stack.

Native processes avoid Docker VFS disk amplification:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
.venv/bin/python infrastructure/local.py
```

The launcher prepares tables, starts fourteen independent services on ports 8111–8124,
an independent queue worker, and the gateway on 3000. It inherits environment
variables; it does not automatically load `.env`. Ctrl-C stops its child processes.
For actual PostgreSQL and tracing with native application processes:

```bash
docker compose -f docker-compose.yml -f infrastructure/native-backends.yml up -d postgres jaeger
DATABASE_URL=postgresql+psycopg://agent:local-development@127.0.0.1:5432/agent \
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318 \
.venv/bin/python infrastructure/local.py
```

Do not start both application launchers on port 3000. Full all-container startup
remains unverified on this environment's 8GB/VFS disk.

## Single agent, queue and Supervisor

```bash
export API_TOKEN=local-development-token
curl -s http://localhost:3000/execute \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"intent":"find laptop","max_price":1500,"mode":"AGENT"}'

# Returns 202 immediately; the separate worker claims the durable task.
curl -s http://localhost:3000/executions \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: supervisor-example-1' \
  -d '{"intent":"find laptop and investigate simulation regression","mode":"SUPERVISOR","limits":{"max_steps":30,"deadline_seconds":120}}'
```

`STATIC` performs the predefined read-only product workflow. `HYBRID` uses its
product fast path and falls back to the agent after an incomplete result. `AGENT`
runs one planner. `SUPERVISOR` delegates to specialists and aggregates their evidence.
Specialists have separate tool allowlists; the Supervisor has no business tools.
Delegation is sequential, with parallel independent tools within a specialist.
All planner turns and specialists share one durable execution budget and deadline.

The offline planner recognizes supported intent keywords; structured `max_price`
is authoritative. Search can fall back to the independent Index service. Incomplete
results and malformed model replies feed bounded replanning. Missing evidence is
never promoted to a verified answer. Equivalent archives/cache cover metrics, logs
and pricing as well as search. Historical memory is context rather than current evidence. Simulation explanations distinguish observed
regression/configuration changes from unconfirmed causal hypotheses.

| Endpoint | Behavior |
| --- | --- |
| `GET /tools` | Discover only permitted tool schemas |
| `POST /tools/{name}/invoke` | Validate and invoke a tool; cannot bypass mutation approval |
| `POST /execute` | Await execution or return an approval/clarification pause |
| `POST /executions` | Submit durable AGENT or SUPERVISOR work; returns 202 |
| `GET /executions/{id}` | Read own execution and evidence |
| `POST /executions/{id}/cancel` | Fence subsequent checkpoints; in-flight remote effects may finish |
| `POST /executions/{id}/resume` | Explicit recovery; background work is requeued |
| `POST /executions/{id}/input` | Continue clarification with `{"intent":"..."}` |
| `GET /approvals/{id}` | Requester or authorized reviewer inspects the exact action |
| `POST /approvals/{id}/decision` | Independent reviewer approves/rejects with `{"approve":true}` |

Execution creation and initial queue insertion are atomic. Worker and execution
leases renew every third of their 15-second TTL. A crashed worker is reclaimed
after expiry; stale workers cannot overwrite state or acknowledge another worker's
job. Planned actions and logical tool budgets are checkpointed before dispatch,
and successful results are saved individually. Inference budgets are reserved
before requests; uncertain usage after a crash remains conservatively charged.

Delivery is at least once. A crash after a remote commit can replay a tool call.
Job/Storage services deduplicate by principal, service and stable operation key,
and reject key reuse with different arguments. Their mock effects are durable job
submission descriptors and stored task records, not a real compute scheduler or
object store. SQLite is convenient locally; PostgreSQL is the deployment backend.

## Real model and identity

Set `LLM_PROVIDER=openai`, `LLM_BASE_URL` (including `/v1`), `LLM_MODEL` and
`LLM_API_KEY`. Set `LLM_JUDGE=true` for model evidence assessment. The provider must
support JSON Schema response format and token usage reporting. The judge can
reject deterministic successes but cannot override missing/invalid evidence.
No model can expand permissions, register endpoints, reset budgets or approve writes.
Planner output schemas depend on role and unfinished evidence requirements, so a
completed specialist is not repeatedly delegated. The wire protocol uses
CALL_TOOLS_PARALLEL for one or more tool calls, while legacy CALL_TOOL remains
supported internally. Server-returned JSON is validated again locally. Rate-limit
responses have bounded Retry-After backoff inside the original execution deadline.
`LLM_MAX_COMPLETION_TOKENS` defaults to 2000; optional `LLM_REASONING_EFFORT=low`
can reduce reasoning overhead on compatible models.

Groq configuration used for live testing (key supplied separately through environment):

```bash
export LLM_PROVIDER=openai
export LLM_BASE_URL=https://api.groq.com/openai/v1
export LLM_MODEL=openai/gpt-oss-20b
export LLM_REASONING_EFFORT=low
export LLM_JUDGE=true
```

For production identity, configure `AUTH_MODE=jwt`, `JWT_PUBLIC_KEY`, `JWT_ISSUER`,
`JWT_AUDIENCE` and `SERVICE_TOKEN`. RS256 is the default; ES256 is also supported.
Signature, algorithm, expiry, issued-at, issuer, audience and subject are checked.
Token `scope` is intersected with server `API_PERMISSIONS`; client headers cannot
select identities or add permissions. The same internal service token must be set
on every service, gateway and worker. Use private networking and TLS in deployment.
Static public-key configuration requires operator-managed key rotation.

Write requests use `mode: SUPERVISOR` and an operation intent such as `submit job`
or `store artifact`. The Operation Agent proposes the exact action, pauses at
`WAITING_FOR_APPROVAL`, and exposes its approval ID. The reviewer needs
`operations:approve` in both the signed token's scope and server permission cap.
The requester cannot approve their own action, even if they have this scope.
Approval cannot authorize changed arguments or another execution. Approval,
state continuation and queue reactivation commit atomically. The worker resumes
with the requester's original permission snapshot intersected with current server
policy, never the reviewer's privileges. Human wait time counts against the
original deadline (maximum 120 seconds); expired requests need a new execution.
Demo-token mode deliberately has no independent reviewer identity.

## Long-term memory and recovery

Agent executions recall owner-scoped notes, preferences and successful historical
episodes. `POST/GET /memories`, `PATCH/DELETE /memories/{id}` support explicit capture,
retrieval, versioned editing and forgetting. `use_memory:false` and `remember:false`
independently disable recall/capture. TTL, permission filtering, deletion tombstones
and bounded prompt context are implemented; retrieval currently uses lexical ranking.

Write proposals expose the server-owned `compensate_on_failure` grant. When approved,
a failed/cancelled workflow may reverse its original Job/Storage effects using a
durable journal and stable keys. Compensation has a 10-second grace limit and three
attempts per effect; unresolved outcomes are `MANUAL_REQUIRED`, never claimed as
rolled back. Remote tombstones block late writes after reversal. Owners can inspect
recovery through execution APIs and request bounded settlement with
`POST /executions/{id}/compensate`. Completed workflows are preserved.

See [memory and recovery](docs/MEMORY_AND_RECOVERY.md) for semantics, API examples,
security boundaries, failure handling and continuous regression instructions.

## Verification

```bash
.venv/bin/pytest -q
# Opt-in real PostgreSQL recovery test:
TEST_DATABASE_URL=postgresql+psycopg://agent:local-development@localhost:5432/agent \
  .venv/bin/pytest tests/integration/test_postgres_recovery.py -q
# Start only the PostgreSQL/Jaeger backends, stop any app already on port 3000:
.venv/bin/python infrastructure/acceptance.py
# Start the demo app before running the original smoke/benchmark scripts:
.venv/bin/python infrastructure/smoke.py
.venv/bin/python tests/load/benchmark.py --requests 20 --concurrency 4
.venv/bin/python tests/load/reliability.py --rounds 5
# After configuring real provider environment variables:
RUN_LIVE_LLM=1 .venv/bin/pytest tests/evaluation/test_live_llm.py -q
```

The acceptance launcher creates ephemeral RSA identities in memory, starts the
actual HTTP services and independent worker, verifies cross-domain delegation,
reviewed writes, memory isolation/forgetting, approved rollback, tenant isolation
and idempotency against PostgreSQL, then
stops its children. It does not contact a paid model unless configured to do so.
Tests include actual SIGKILL recovery, replay after a remote write commit,
compensation crash windows and deletion replay protection. A GitHub Actions workflow
runs PostgreSQL checks and repeated fault scenarios on pushes, pull requests and daily.

## Architecture and limits

See [architecture](docs/ARCHITECTURE.md), [ADRs](docs/adr/) and the
[original specification](docs/SPECIFICATION.md). OpenTelemetry spans include planner
role, tool calls and evaluation. Prometheus covers HTTP latency, tools, steps,
tokens and execution outcomes. Recorded benchmarks use a mock planner and do not
represent real inference latency or costs.

Groq live planner/Judge and supervised workflow acceptance are recorded in
[acceptance-groq.json](docs/acceptance-groq.json). Other providers need separate acceptance.

Remaining deployment work includes full Compose acceptance on an adequate host,
shared rate limiting, automatic signing-key rotation, semantic memory retrieval,
immutable audit retention, arbitrary-domain evaluators, free-text PII filtering,
network-level egress enforcement, monetary budgets and endurance testing. Redis
is provisioned but currently unused. Schema bootstrap is additive; destructive
schema changes need versioned migrations. Shared state assumes trusted workers
and synchronized clocks. The system is an executable implementation, not production
certification.
