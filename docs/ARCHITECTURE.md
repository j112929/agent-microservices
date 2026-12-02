# Architecture

```mermaid
flowchart TD
  C[Client] --> G[FastAPI gateway: authentication and rate limit]
  G --> R[Intent router]
  R --> S[Static product workflow]
  R --> A[Bounded single-agent runtime]
  A --> P[Replaceable planner: mock or OpenAI-compatible]
  P --> V[Deterministic policy validation]
  V --> T[Restricted tool gateway]
  S --> T
  A <--> D[(PostgreSQL CAS checkpoints)]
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
