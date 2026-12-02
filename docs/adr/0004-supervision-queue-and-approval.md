# ADR 0004: Scoped specialists, SQL queue and independent approval

Status: accepted; supersedes the initial read-only runtime and manual-only recovery
limitations of ADRs 0001–0003. JWT identity supersedes fixed demo identity when enabled.

A Supervisor delegates with typed DELEGATE actions to Search, Analysis and Operation
planners. Specialists use RETURN to hand evidence back. They run sequentially under
one checkpointed parent execution; independent tool calls still run concurrently.
This avoids nested budgets, delegation cycles and duplicate child-job ownership.
Supervisor has no business tools. Specialist tool names and permissions are both
checked, preventing access through a shared permission alias. LLM prompts receive
the active role and discoverable tools; they cannot alter role registration.

Use a database queue rather than adding a second distributed correctness system.
Execution and queue rows are inserted in one transaction. Claims use compare-and-swap
and renewable opaque lease tokens. Runtime leases fence checkpoints independently.
A worker dying without release is reclaimed after TTL; old acknowledgments are
ignored. Queue availability uses bounded exponential backoff, while task execution
retains its original deadline. SQLite supports development; PostgreSQL supports
independent worker processes. No exactly-once or transactional network guarantee
is claimed. Redis is optional future acceleration, not a correctness dependency.

Planner steps and conservative inference token reservations are persisted before
calling a model. Action journals and logical tool-call charges are persisted before
dispatch. A crash retains uncertain inference charges; successful responses reconcile
reported usage. Tool retries are bounded separately. Completed tool results are
checkpointed individually, even if another parallel operation is interrupted.

Operation proposals pause at WAITING_FOR_APPROVAL. A different signed JWT subject
with operations:approve reviews the immutable action. Approval is bound to execution,
owner, exact parameter hash and expiry. Decision, state continuation and queue reset
share one transaction, closing the lost-wakeup window. Model output cannot supply an
approval grant. Direct tool invocation has no approval path. Job/storage mocks use
durable downstream idempotency, including replay after remote commit before a checkpoint.
The approval does not reset the original deadline or grant reviewer privileges.

JWT mode accepts only RS256/ES256, validates required claims, caps scopes by server
configuration and requires internal service credentials. Authorization snapshots
are captured at submission and intersected with current policy when executing.
Public keys are configured explicitly; automatic JWKS rotation is future work.
An explicit demo mode remains for offline tests; it cannot self-approve writes.

Deterministic evidence checks precede optional model judgment. Feedback drives
bounded replanning; an independent index is a concrete alternative to failed search.
Model judgment can downgrade evidence but cannot upgrade deterministic failure.


Groq acceptance exposed a provider incompatibility with a nullable target-role
union. The schema now requires a concrete role for DELEGATE and null for other
turns. It allows delegation only to domains still lacking evidence and constrains
completed specialists to RETURN. Wire tool actions use one list-based parallel
variant, including single calls, avoiding ambiguous cardinality labels. Every
provider reply is locally JSON-Schema validated before runtime policy validation.
Compact role-scoped context avoids unnecessary prompt duplication. Retry-After
handling remains bounded by the original deadline; no quota/budget bypass is used.
