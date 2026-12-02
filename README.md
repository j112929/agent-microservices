# Agent-Oriented Microservices

Runnable Python 3.12 implementation of a probabilistic control plane over a deterministic
HTTP data plane. Includes independent mock services, a restricted tool gateway, an
optional OpenAI-compatible planner, offline deterministic planner, durable execution
checkpoints, evidence validation, and static / agent / hybrid execution.

## Run with Docker Compose

```bash
cp .env.example .env
# Replace the local demo token before exposing the API outside local development.
docker compose up --build -d
curl http://localhost:3000/health
```

Interactive API documentation: `http://localhost:3000/docs`.
Prometheus: `http://localhost:9090`; traces: `http://localhost:16686`.
PostgreSQL has a named volume. Internal business services and databases have no
published host ports. The gateway is on port 3000. Demo credentials and fixture
data are for local development. `docker compose down` preserves execution state.

To run without Docker:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
.venv/bin/python infrastructure/local.py
```

The launcher starts eight independent service processes on ports 8111–8118 and the
gateway on 3000, using SQLite in this directory. Ctrl-C stops its child processes.

For the low-disk Cloud environment used during validation, run PostgreSQL and
Jaeger in Docker while keeping the eight service processes independent:

```bash
docker compose -f docker-compose.yml -f infrastructure/native-backends.yml up -d postgres jaeger
DATABASE_URL=postgresql+psycopg://agent:local-development@127.0.0.1:5432/agent \
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318 \
.venv/bin/python infrastructure/local.py
```

Do not run both application launchers on port 3000 at the same time. Full-stack
container startup still needs validation on a Docker host with enough disk.
See [the validation record](docs/VALIDATION.md) for measured results and limits.

## Examples

```bash
export API_TOKEN=local-development-token
curl -s http://localhost:3000/tools -H "Authorization: Bearer $API_TOKEN"

curl -s http://localhost:3000/execute \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: product-example-1' \
  -d '{"intent":"Find a laptop under 1500 matching my preferences and available now","max_price":1500,"mode":"AGENT"}'

curl -s http://localhost:3000/execute \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"intent":"Why did simulation metrics regress by 10%?","mode":"AGENT"}'

curl -s http://localhost:3000/execute \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"intent":"find laptop","mode":"HYBRID"}'

curl -s http://localhost:3000/tools/search/invoke \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"parameters":{"query":"laptop","max_price":1500}}'
```

The mock planner routes by supported intent keywords; it does not parse arbitrary
natural language constraints. Use structured `max_price` for an authoritative price
cap. All services return synthetic fixture data, not live inventory or simulations.

`AGENT` responses include `execution_id`, evidence, step history, usage, remaining
budget and state version. `GET /executions/{id}` reads owned state;
`POST /executions/{id}/resume` recovers nonterminal state after the lease expires;
`POST /executions/{id}/cancel` requests cancellation. Already-started remote calls
may finish; cancellation prevents subsequent checkpoints and scheduling.
`POST /executions/{id}/input` with `{"intent":"profile"}` continues a clarification
within its original deadline and budget. Start a new execution if it has expired.
Requests currently await completion; there is no background job queue or streaming.

`STATIC` supports the predefined product workflow. `HYBRID` selects it for product
intents and falls back to the agent on an incomplete static result. Other intents
use the agent. Static responses do not use the durable agent state/idempotency
contract; the static workflow performs reads only.

## Tests and benchmarks

```bash
.venv/bin/pytest -q
# First start Compose or the local launcher:
.venv/bin/python tests/load/benchmark.py --requests 20 --concurrency 4
# Optional repeatable HTTP checks against a real PostgreSQL-backed stack:
.venv/bin/python infrastructure/smoke.py
```

The benchmark records QPS, P50/P95/P99, errors, tool calls and tokens by mode in
`benchmark-results.json`. It uses mock LLM decisions; its timings do not represent
real LLM performance. The demo rate limit is 120 requests/minute per process; keep
three-mode runs below that or deliberately measure throttling. Excludes container
startup and image builds. Latency and error experiments can set
`SIMULATED_LATENCY_MS` and `FAILURE_RATE` per service in Compose. Tool retries are
bounded and only repeat read operations or declared idempotent operations.

HTTP request ID and W3C trace context propagate through gateway and service calls.
`/metrics` exposes request counters, latency histograms, tool outcome counters,
planning steps, tokens and execution outcomes. Jaeger receives OTLP over HTTP.

## Optional real model

Configure server-side `LLM_BASE_URL` (including `/v1`), `LLM_API_KEY`, and `LLM_MODEL`.
The gateway defaults to the offline mock when `LLM_BASE_URL` is absent. Pass these
variables into the gateway container explicitly if using Compose. A provider must
support JSON Schema response format and report token usage. Provider calls receive
only discoverable tools and bounded state; deterministic policy remains authoritative.
Actual external-provider calls have not been tested without credentials.

## Architecture and remaining work

See [PLAN.md](PLAN.md), the [original specification](docs/SPECIFICATION.md), and
[architecture decisions](docs/adr/). PostgreSQL stores CAS-protected state. SQLite is
the local fallback. Redis is provisioned, but shared caching and coordination are
not integrated yet. HTTP is implemented; gRPC is an adapter contract only.

This is an executable vertical slice, not production certification. Remaining work
includes an automatic recovery worker, migrations, distributed rate limiting,
internal service authentication, robust tenant identity, an actual LLM judge,
semantically equivalent tool fallback selection, generalized intent routing,
monetary cost accounting, infrastructure resource dashboards, chaos/load endurance
tests, a human approval UI, free-text sensitive-data filtering and external network
policies. High impact operations fail closed. Do not expose the mock services as
trusted production services.
