# ADR 0003: Evidence before claims, fail-closed security

Status: accepted

Deterministic evidence requirements precede optional model judgment. Missing,
invalid or inconsistent evidence yields uncertainty or a partial response. The
simulation demo explicitly labels a configuration explanation as a hypothesis;
only a controlled rerun can establish causation. Tool text is untrusted input.

A fixed demo token maps to a fixed principal and server-configured permissions.
Client headers cannot choose another identity or grant permissions. Profile tools
also check resource ownership. High impact tools fail closed with APPROVAL_REQUIRED;
no approval workflow is implemented. All automatic agent tools are read-only.

Retries have exponential backoff with jitter. Circuit breakers and semaphores
bound failure amplification. Request logs exclude bodies and credentials. Tool
audit logs include principal, registered tool, outcome and attempt count. Named
credential fields are redacted before checkpointing. Free text PII detection is
not implemented. A per-process rate limit protects the local demo; production
requires shared rate limiting, OIDC/JWT, tenant isolation, internal service auth,
secret rotation, audit retention and network egress enforcement outside Python.

Token admission uses a conservative UTF-8 byte estimate with framing reserve for
OpenAI-compatible BPE models and the provider's reported actual usage. The local
runtime rejects further work at its cap. Exact pre-charge accounting for arbitrary
provider tokenizers and monetary budgets requires provider-specific tokenization
and billing contracts.
