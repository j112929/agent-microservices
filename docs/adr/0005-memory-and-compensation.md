# ADR 0005: Untrusted long-term context and approved reversible effects

Status: accepted

Use the existing relational backend for memory, equivalent-source metadata and
recovery journals, avoiding a new correctness dependency. Memory retrieval is
bounded and owner/permission scoped. Only successful checkpoints capture curated
facts; raw prompts, current prices/stock and model-generated causal claims are not
promoted to reusable evidence. TTL, revisions, forgetting and tombstones handle
lifecycle. Transient prompt context is excluded from checkpoint serialization.

Equivalent reads are selected from an operator registry, with identical schema
contracts and non-weaker permissions. Aliases retain provenance and use existing
budgets. Domain validators reject numerical, identity and source inconsistencies.
No read fallback may mask an authorization denial or invoke a mutation.

Human approval includes the server-generated rollback grant. Durable intent precedes
forward dispatch. Recovery remains bounded, idempotent and separately authorized
by that original proposal. It does not claim exactly-once execution or distributed
atomicity. Job/Storage reversal tombstones prevent late writes from recreating an
undone effect. Recovery markers and acknowledgment fencing survive crash windows.
Missing approval, revoked permissions and exhausted recovery limits require explicit
manual intervention. A model cannot invent a rollback grant or extend its deadline.

Continuous fault regression is reproducible locally and scheduled in GitHub Actions.
It complements real HTTP/PostgreSQL acceptance; it does not substitute for sustained
production load or actual business integrations.
