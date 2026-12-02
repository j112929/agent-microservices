# Implementation progress

Initial executable vertical slice, 2026-12-02. The original specification is in
`docs/SPECIFICATION.md`. Completion below means implemented and locally tested,
not production certification. No multi-agent system is introduced.

| Phase | Status | Implemented | Remaining acceptance / production work |
| --- | --- | --- | --- |
| 1: deterministic baseline | Implemented; container acceptance limited | Four independent typed services, static workflow, latency/fault injection, health, structured logs, request ID, W3C tracing, real HTTP smoke and benchmark | Full all-container execution on a host with sufficient disk / overlayfs; current VFS host exhausts its 8GB disk |
| 2: tool gateway | Complete locally | Registry, discovery, schemas, authorization hook, resource ownership, endpoint allowlist, HTTP adapter and gRPC contract, structured failures | Real gRPC transport is optional and not implemented |
| 3: single-agent planning | Complete locally | Six action types, parallel tool calls, replaceable OpenAI-compatible provider, deterministic mock, step/token/tool/deadline limits, read-only policy | External model acceptance needs credentials; arbitrary tokenizers need exact token admission |
| 4: stateful runtime | Core implemented | PostgreSQL/SQLite checkpoints, leases, CAS, scoped idempotency keys, explicit resume/cancel/input APIs, operation result reuse, bounded jitter retries, hard limits | Automatic recovery worker, lease renewal for longer executions, migrations, durable write outbox; in-flight reads can replay after crash |
| 5: evaluation | Partial | Deterministic completeness/consistency checks, typed outcomes, uncertainty, partial results, non-authoritative Judge extension | Real LLM judge, automatic alternative-tool recovery and generalized evidence reasoning |
| 6: observability | Core implemented | OTLP/Jaeger traces verified across five services, Prometheus HTTP/tool/step/token/outcome metrics, 3-mode load script and recorded local sample | Cost, accuracy, unsupported-claim, replanning, CPU/memory dashboards; sustained load and chaos testing |
| 7: hybrid routing | Core implemented | STATIC/AGENT/HYBRID, deterministic product fast path with incomplete-result agent fallback | Richer complexity/latency/transaction routing policies and shared total budgets across future workflow types |
| 8: demos | Complete for mock fixtures | Evidence-backed product discovery and simulation regression investigation, config/log/quality mock endpoints | Real business integrations and controlled causal validation |
| 9: security/reliability | Partial | Least privilege, profile ownership, untrusted-output boundary, credential-field redaction, per-process rate limit, circuit breakers, bulkhead, tool audit events, fail-closed high-impact approval | Production identity, internal service auth, shared rate limiting/caching with Redis, free-text PII filtering, out-of-band human approval, immutable audit retention, network-level egress controls |

## Validation

See `docs/VALIDATION.md` and `docs/benchmark-local.json`. Automated tests and actual
HTTP/DB/trace checks passed. SQLite is used in isolated tests; real-network smoke
uses PostgreSQL. External model and full all-container validation are explicitly
unverified. Redis is provisioned but not used for current correctness.

## Next implementation increments

1. Finish failure-driven replanning and alternative-tool evaluation scenarios.
2. Add a background recovery worker, migrations and crash-window tests on PostgreSQL.
3. Wire Redis-backed shared limits/cache and production authentication.
4. Integrate an optional real LLM judge without overriding deterministic policies.
5. Add cost/quality metrics, endurance benchmarks and network/approval hardening.
