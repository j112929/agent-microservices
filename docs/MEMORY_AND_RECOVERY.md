# Long-term memory and failure recovery

## Memory across executions

`long_term_memories` stores explicit user notes/preferences and curated successful
execution episodes in PostgreSQL or SQLite. A completed profile lookup can remember
its preference tags. Regression episodes include the observed historical change,
run labels and configuration field names, without turning a causal hypothesis into
a confirmed conclusion. Prices and stock are not saved as reusable current facts.
A success checkpoint and its automatic memories commit in the same transaction;
deterministic IDs prevent duplicate memories after checkpoint replay.

Memory retrieval is lexical relevance + preference priority + recency, with up to
1000 active owner records considered, at most five planner memories and an 8KB
context ceiling. It is not vector/embedding search. Each automatic memory retains
source execution, capture time, expiry and permission requirements. Another user's
records are never candidates; revoked permissions hide protected memories.

Historical context is untrusted and may be stale. It cannot grant permissions,
approve writes or satisfy current evidence requirements. The model must call tools
to confirm current business facts. Memory content is transient in the planning
snapshot and excluded from stored execution JSON, so forgetting removes it from
future planning turns rather than leaving a reusable copy in every checkpoint.
Already-sent model requests cannot be recalled. Normal execution evidence/audit
records have their own retention policy, distinct from long-term memory.

```bash
curl http://localhost:3000/memories -H "Authorization: Bearer $API_TOKEN"
curl -X POST http://localhost:3000/memories \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"kind":"preference","text":"Prefer lightweight laptops","ttl_seconds":2592000}'
curl -X PATCH http://localhost:3000/memories/MEMORY_ID \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"version":1,"text":"Prefer battery life"}'
curl -X DELETE http://localhost:3000/memories/MEMORY_ID \
  -H "Authorization: Bearer $API_TOKEN"
```

Notes/preferences created by users can be revised with optimistic version checks.
Automatic memories preserve their provenance and are immutable, but can be deleted
by the owner. TTL defaults to 30 days, maximum one year for user entries. Workers
purge expired content in batches every minute. Forget/expiry tombstones retain only
identifiers and owner metadata, preventing stale successful checkpoints from
resurrecting deleted content. Owner-row locks serialize forgetting and capture.
Known credential token patterns are redacted; this is not general free-text PII
classification. Account erasure and audit/tombstone retention need deployment policy.

Agent requests accept `use_memory:false` to suppress recall and `remember:false`
to suppress automatic capture. These controls are independent. Static workflows
retain their existing read-only API behavior.

## Equivalent read tools and domain checks

Operators register `fallback_for` only on read tools with compatible input/output
schemas and at least the canonical tool's permissions. Concrete independent mock
endpoints are provided for Search → Index, Metrics → Metrics Archive, Logs → Logs
Archive, and Pricing → Pricing Cache. Alternatives keep their actual source names
in the tool history and are normalized only for domain evidence requirements.

Fallbacks are journaled, charged to the same step/tool budgets and checked against
specialist allowlists. Each alternate is attempted once per execution; its transport
retries are separately bounded. Authorization/input failures cannot trigger a
fallback. Mutation tools never use alternate-source routing.

Validators now reject inconsistent regression arithmetic, mismatched run pairs,
non-finite/non-positive prices, duplicate product IDs, unsuccessful operation
acknowledgments and disagreeing primary/alternate results. Hypotheses are generated
from actual changed configuration fields; no change produces no invented explanation.
Missing or conflicting evidence is explicit and feeds bounded replanning.
Current backup services use fixtures; production adapters must enforce freshness
and equivalent business semantics, not just compatible JSON schemas.

## Approved compensation, not distributed transactions

Agent requests default to `rollback_on_failure:true`. Before a write is proposed,
the server binds `compensate_on_failure` into the exact human-reviewed Action.
The field is server-controlled, excluded from the LLM output schema. The approver
sees whether rollback is authorized. An explicit request opt-out is also visible
in the reviewed action. Old approvals without this grant cannot acquire rollback
rights retroactively.

A write must have an operator-allowlisted idempotent compensation endpoint when
rollback is requested. The runtime records a durable PLANNED intent before remote
dispatch and APPLIED after acknowledgment. Failure/cancellation begins recovery;
serial effects are reversed in reverse admission order. Parallel independent effects
have no dependency ordering. A recovery marker prevents forward scheduling after a
crash, even if the execution checkpoint predates the start of rollback.

Recovery has a server-owned 10-second grace budget and at most three durable
attempts per effect; transport retries are bounded too. This grace is separate from
the original forward deadline and cannot be modified by the LLM. Recovery resumes
after a worker crash with the same stable operation keys. Lease checks and per-attempt
fencing prevent stale acknowledgments from overwriting newer compensation results.
An admission expiry does not revoke rollback of an already-authorized effect;
current requester/server permissions still apply. Reviewer privileges are never used.

Job cancellation and Storage deletion are implemented for the mock task records.
Services serialize forward/reverse operations by owner + service + original key.
A reversal tombstone is written even when the forward request has not arrived yet,
so a late or replayed write cannot resurrect a compensated effect.

Compensation is at least once and best effort. `UNDO_PENDING` means recovery can
retry; `MANUAL_REQUIRED` means permission, deadline or attempt limits prevented a
verified reversal. Only `COMPENSATED` is reported as rolled back. An unavailable
or irreversible external system cannot be made atomic by an agent.

`GET /executions/{id}` includes recovery status. Owners can request another bounded
settlement via `POST /executions/{id}/compensate` for failed/cancelled workflows;
this neither creates a new approval nor resets recovery limits. Completed workflows
are not undone by this API. Failed/compensated workflows do not become successful
long-term memories.

## Continuous reliability checks

```bash
python tests/load/reliability.py --rounds 5 --report reliability-results.json
```

Fresh test processes repeatedly exercise memory isolation/expiry/forgetting,
read fallbacks, circuit breakers, queue leases, actual SIGKILL takeover, remote-write
replay and compensation crash windows. Each round is capped at 120 seconds and any
failure exits nonzero. Reports include revision, dirty-worktree flag, scenarios,
round counts and durations; they are regression evidence, not production uptime/SLOs.

`.github/workflows/reliability.yml` runs on push, pull request, daily schedule and
manual dispatch. Its full suite enables the PostgreSQL takeover check; five fresh-process fault
rounds use isolated SQLite databases, then upload a report. Live model tests remain opt-in and no provider credentials
are used by this workflow. Deployment in GitHub is subject to repository Actions
settings; local passing results do not claim that a hosted run has passed.

Prometheus adds memory retrieval, fallback and compensation result counters. Audit
events distinguish forward and compensation calls. Full all-container acceptance,
real business adapters, semantic memory retrieval, retention policy and long-duration
production load/chaos testing remain separate deployment work.
