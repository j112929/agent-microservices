# Architecture

![Supervisor Agent architecture: Search, Analysis and Operation agents with their services and shared state, policy and observability](images/supervisor-agent-architecture.svg)

The overview below follows this logical structure. Specialists currently execute
sequentially in a shared runtime; business services use mock implementations.

```mermaid
flowchart TD
  C[Client] --> G[FastAPI gateway: authentication and rate limit]
  G --> R[Intent router]
  R --> S[Static product workflow]
  R --> A[Bounded single-agent / supervised runtime]
  G --> Q[(Durable SQL task queue)]
  Q --> W[Independent worker with renewable lease]
  W --> A
  A --> SU[Supervisor]
  SU --> SA[Search Agent]
  SU --> AA[Analysis Agent]
  SU --> OA[Operation Agent]
  OA --> AP[Independent identity approval]
  AP --> T
  A --> P[Replaceable planner: mock or OpenAI-compatible]
  P --> V[Deterministic policy validation]
  V --> T[Restricted tool gateway]
  S --> T
  A <--> D[(PostgreSQL CAS checkpoints)]
  A <--> LT[(Owner-scoped long-term memory)]
  A --> RC[Approved compensation journal]
  RC --> T
  A --> E[Evidence evaluator]
  T --> B[Validation / authorization / retries / circuit breaker]
  B --> M[Independent HTTP mock services]
  G --> O[Prometheus and OTLP tracing]
```

The decision plane chooses structured actions; deterministic policy owns authority.
The tool registry is immutable from the API and model perspective. Operators own
endpoint configuration, identity permissions and budgets. Tools are discoverable
only when the principal has their permissions. Parallelism is explicit and bounded.

The runtime stores the original absolute deadline, token usage, step count,
operation results and action history. Worker leases and CAS reject concurrent
updates. Reads may replay after a crash between a remote result and durable save.
Cancellation invalidates the current version. A resumed worker cannot silently
write over it. No network call or model can grant itself a new budget.

Supported product results require profile, search, price and inventory evidence
(unless search returns no candidates). Regression findings require metric,
configuration, log and data-quality evidence. Explanations distinguish observed
changes from causal hypotheses. Missing evidence remains explicitly missing.

For detailed tradeoffs, operational limits and production gaps, see ADRs and PLAN.


Follow-up: specialists share one persisted budget and evidence state. Their role
allowlists are checked independently of tool permission strings. A supervisor
cannot call business tools. The queue stores W3C trace context, so asynchronous
worker spans and downstream service spans continue the initiating request trace.
Worker metrics are exposed internally on port 9101. JWT mode replaces the demo
identity with issuer-verified subjects and capped scopes. Approved writes retain
the original owner, exact action and stable downstream idempotency key.

Long-term memory and bounded approved recovery are described in
[Memory and Recovery](MEMORY_AND_RECOVERY.md). Historical context remains separate
from current evidence; unresolved reversals require manual attention.
