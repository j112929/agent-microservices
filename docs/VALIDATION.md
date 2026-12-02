# Memory and recovery validation

2026-12-02. PostgreSQL-enabled tests: 61 passed, 1 opt-in external model test
skipped for this increment. Earlier Groq acceptance below remains historical and
was not rerun as part of these deterministic fault tests.

- Cross-execution memory survives restart and is filtered by owner, permissions,
  expiry and prompt size. Revision conflicts and deletion replay are covered.
- Historical memory cannot satisfy missing current evidence. Failed workflows do
  not become successful episodes. Forgetting resists replay of completed checkpoints.
- Alternate Metrics/Logs sources succeed after primary failures; upstream permission
  denial does not trigger fallback. Numerical, run-pair, price, source and operation
  inconsistencies are rejected. Unchanged configuration produces no fabricated cause.
- Approved later-step failure/cancellation reverses mock effects. Recovery after an
  undo commit reuses its stable key; stale acknowledgments cannot resurrect pending
  recovery. Unavailable rollback stops at explicit MANUAL_REQUIRED with bounded attempts.
- Late forward writes are rejected after an undo tombstone.
- Real HTTP + PostgreSQL + JWT + independent worker acceptance passed with memory
  isolation/forgetting and approved compensation after a forward budget failure:
  `acceptance-memory-recovery.json`.
- Five fresh-process fault regression rounds passed: `reliability-local.json`.
  The recorded revision is the base commit with a dirty worktree, explicitly noted
  by the report; this is not a production availability or long-duration load claim.
- GitHub Actions now defines push/PR/daily/manual regression; hosted results depend
  on an actual runner execution and are not inferred from local success.

---

# Follow-up validation: durable supervised execution

Date: 2026-12-02.

- Default suite: 45 passed, 2 opt-in tests skipped. Final PostgreSQL-enabled suite:
  46 passed, 1 live-model test skipped; the Groq live-model test was separately
  enabled and passed (1 passed). All 47 tests were exercised successfully across
  these runs.
- A separate worker process was actually SIGKILLed after committing a tool checkpoint;
  another worker reclaimed the leases without repeating that successful tool.
- Replay after remote job commit, before local result checkpoint, produced one durable effect.
- Malformed model output triggers bounded feedback/replanning; schema-compatible
  planner/Judge interactions are exercised with a wire-format model fixture.
- Groq `openai/gpt-oss-20b` live planner + Judge test separately enabled and passed.
- Full real-model acceptance passed over actual HTTP/PostgreSQL/JWT: all four agent
  roles, 14 planning turns, 10 tools, one independent batch approval covering both
  Job and Storage writes, no clarification required. Model Judge: SATISFIED.
  Accounted tokens: 27,888 including conservative reservations, not a billing claim.
  See `acceptance-groq.json`. Quota 429s were handled within the original deadline.
- Jaeger confirms the same asynchronous trace across gateway, worker and ten
  downstream services: 12 service identities, 84 spans. Signing/private/API keys
  were temporary and were not committed.
- Deterministic-planner baseline: real PostgreSQL + independent services + independent worker + RS256 JWT:
  Supervisor → Search → Analysis → Operation completed in 12 planning turns and
  10 tool calls. Two writes were independently approved. Requester approval attempts
  and cross-user state reads were rejected. See `acceptance-local.json`.
- Additive schema bootstrap, Compose config, queue ownership and stale-worker fencing
  are checked. Full all-container startup remains unverified due to VFS disk limits.

The benchmark below predates the follow-up changes and is historical, not a new
performance claim for the supervised runtime.

---

# Validation record

Date: 2026-12-02. Python 3.12.14. All data and planner decisions are synthetic.

- Automated suite: 27 passing unit, integration and evidence evaluation tests.
- Real HTTP: independent service processes, real PostgreSQL 16 in Docker.
- Product discovery: STATIC, AGENT and HYBRID return the in-stock laptop.
- Simulation investigation: observed -10% change; causal explanation remains a hypothesis.
- Real PostgreSQL: durable readback, duplicate-key reuse, mismatched-key conflict,
  and completed state retained after all application processes restarted.
- Jaeger: 9 service names registered; a product trace includes gateway, profile,
  search, inventory and pricing under the same trace ID (28 spans).
- Metrics endpoint exposes tool invocation and request series.
- Compose configuration validates. A full application image was built with a
  temporary build-secret CA mount because this environment uses a TLS proxy.
- Running the entire Compose stack was blocked by this machine's 8GB root disk
  and Docker VFS copy amplification. Failed containers and task build images were
  removed; database volumes were retained. The verified running setup uses
  `infrastructure/local.py` plus PostgreSQL and Jaeger containers. Full all-container
  acceptance on a normal overlayfs Docker host remains to be verified.

## Local sample benchmark

20 requests per mode, concurrency 4, warm processes, mock planner, PostgreSQL.

| Mode | QPS | P50 (ms) | P95 (ms) | P99 (ms) | Errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| STATIC | 39.1 | 78.8 | 183.2 | 184.4 | 0% |
| AGENT | 15.5 | 223.6 | 378.8 | 384.1 | 0% |
| HYBRID | 46.8 | 84.3 | 97.4 | 98.4 | 0% |

These small sequential samples are a smoke benchmark, not a statistically controlled
capacity or latency claim. AGENT performs database checkpoints and mock planning;
no real inference latency or token cost is included. Every product request used
four tools. Raw results are in `benchmark-local.json`.
