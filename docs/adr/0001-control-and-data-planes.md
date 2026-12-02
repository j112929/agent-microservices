# ADR 0001: Single-agent control plane, deterministic HTTP data plane

Status: accepted

The repository was empty. Use Python 3.12, FastAPI, Pydantic and HTTP, as requested.
Each deterministic service is independently deployed from one shared image; shared
schema code reduces drift. Independent service release packages can follow later.
A configured service name selects only known handlers; no dynamic imports or code
execution are derived from model output.

The planner emits a discriminated action structure. All tool calls pass through
policy, permission checks, registry lookup, JSON Schema validation, timeouts and
bounded retry. Registry endpoints come only from trusted startup configuration.
HTTP redirects are disabled and response sizes are bounded. The planner cannot
register tools or change credentials, limits, network destinations or approval.

No agent framework or multi-agent coordination is required. An offline mock
provider makes tests and demos reproducible. An OpenAI-compatible provider can
replace it with server-side configuration.

Evidence rendering is deterministic for the two supported domains. Free-form
planner prose is not accepted as verified business facts. Unsupported intents
request clarification. Arbitrary-domain reasoning and a production judge remain
extensions, not advertised capabilities of the mock provider.
