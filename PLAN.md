# Implementation progress

## Latest increment: long-term memory and reliability

- Implemented owner/permission-scoped notes, preferences and historical episodes;
  atomic successful-task capture, TTL/purge, revision CAS, deletion tombstones and
  bounded lexical retrieval. Recalled content is untrusted and excluded from stored
  prompt snapshots; it cannot substitute for current evidence or grant permissions.
- Added equivalent Metrics/Logs/Pricing read sources, metadata contract validation,
  policy-selected budgeted fallbacks and numeric/run/source/operation domain checks.
- Added approved compensation journals, bounded recovery, remote write tombstones,
  crash replay and stale acknowledgment fencing. Irreversible/unavailable operations
  require explicit manual attention rather than a false rollback claim.
- Added repeatable fault-run reports and scheduled GitHub Actions. Five local rounds
  passed; hosted CI success is reported only after a runner actually executes it.
- Real HTTP/PostgreSQL/JWT acceptance verifies memory isolation/forgetting and an
  approved job rollback after budget exhaustion. See `docs/acceptance-memory-recovery.json`.
- See `docs/MEMORY_AND_RECOVERY.md` and ADR 0005 for exact scope and resource limits.

The following section records the preceding Supervisor/Groq delivery.


Updated 2026-12-02. The requested three follow-up increments are implemented in
source and validated with deterministic model fixtures, real Groq inference and
independent HTTP/PostgreSQL processes.
External model acceptance passed with Groq openai/gpt-oss-20b, including a real
Supervisor workflow and model Judge. Live tests remain opt-in to avoid unintended API use. This is not production certification.

## Requested increments

| Increment | Implemented and checked | Open validation / deployment dependency |
| --- | --- | --- |
| Real-provider single-agent loop | OpenAI-compatible structured planner, explicit provider selection, malformed-response feedback, bounded replanning, independent index fallback, deterministic evidence requirements, optional real-model Judge, shared token/deadline admission | Groq single-agent + Judge and full supervised HTTP/PostgreSQL acceptance passed; other providers require their own acceptance |
| Durable stateful workflow | Atomic SQL job submission, independent worker, renewable/fenced queue and execution leases, automatic crash takeover, planned-action journal, incremental result checkpoints, conservative crash token accounting, cancellation, JWT identity and internal service credential, additive table bootstrap | Production signing-key rotation, destructive schema migrations and longer endurance/chaos runs |
| Supervisor + specialists | Typed delegation/return, Search/Analysis/Operation scopes, cross-domain evidence aggregation, global budget, independent-identity approvals, atomic approval+continuation+queue reset, durable downstream idempotency | Job/Storage are deterministic mocks; real business job execution and object storage are integrations, not implemented infrastructure |

## Original specification mapping

| Phase | Current status |
| --- | --- |
| 1: deterministic baseline | Independent services, static orchestration, fault/latency injection, HTTP tracing and baseline benchmark implemented. Full all-container startup remains limited by this 8GB/VFS machine. |
| 2: tool gateway | Registry, discovery, schema validation, permissions, endpoint allowlist, HTTP execution, gRPC extension contract implemented. |
| 3: planner and routing | Structured actions, bounded single-agent execution, mock/real provider selection, parallel tools and feedback-driven replanning implemented. Real-provider contract tests and Groq live acceptance pass. |
| 4: stateful runtime | PostgreSQL/SQLite checkpoints, SQL queue, renewable leases, automatic recovery, CAS, cancellation and downstream idempotency implemented; actual SIGKILL and PostgreSQL takeover checks pass. |
| 5: evaluation | Deterministic multi-domain evidence checks, concrete index fallback, uncertainty/partial answers, bounded replanning, optional OpenAI-compatible Judge implemented. Arbitrary-domain evaluation remains an extension. |
| 6: observability | OTLP trace context persists through queue; role/tool/worker spans and worker Prometheus endpoint added. Monetary cost/quality dashboards and endurance performance still pending. |
| 7: hybrid | STATIC/AGENT/HYBRID and SUPERVISOR modes implemented. General transaction/complexity routing policies remain configurable future work. |
| 8: demonstrations | Product, regression, and combined search+analysis+approved job/storage workflow verified over real HTTP with PostgreSQL. All business data/effects remain mock fixtures. |
| 9: security/reliability | JWT signature/claim validation, server scope caps, identity/role isolation, internal credentials, exact-action independent approval, redaction, circuit breakers, bulkheads and audit events implemented. Distributed rate limiting, free-text PII filtering, network egress policy and immutable audit retention remain deployment work. |

## Evidence

- `docs/VALIDATION.md`: current and historical verification details.
- `docs/acceptance-local.json`: deterministic independent-process HTTP/PostgreSQL/JWT run.
- `docs/acceptance-groq.json`: real Groq Supervisor, three specialists, approved writes and model Judge; 12 traced services.
- `tests/integration/test_crash_process.py`: real SIGKILL recovery.
- `tests/integration/test_next_runtime.py`: leases, fallback, scopes, remote-commit replay.
- `tests/integration/test_auth_approval.py`: JWT, approvals and tenant/idempotency isolation.
- `tests/integration/test_model_loop.py`: structured provider loop and model Judge contract.
- `tests/evaluation/test_live_llm.py`: opt-in external inference acceptance.

No Redis correctness dependency is introduced. Specialists are sequential logical
agents under a shared execution; tool calls can be concurrent. No unbounded nested
agent creation or independent child budgets are allowed.
