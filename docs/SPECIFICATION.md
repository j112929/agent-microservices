# Project: Agent-Oriented Microservices Architecture

## 1. Project Objective

Build a production-oriented Agent Microservices Framework that extends traditional microservice architecture with an LLM-powered decision and orchestration layer.

Core architectural principle:

**Probabilistic Control Plane + Deterministic Data Plane**

The Agent should dynamically determine:

- Whether additional information is required.
- Which microservices to invoke.
- What parameters to provide.
- Whether tools can execute in parallel.
- Whether intermediate results satisfy the user intent.
- Whether to retry, replan, clarify, or return a final response.

Existing microservices remain responsible for deterministic business logic and reliable execution.

## 2. Engineering Requirements

- Inspect the existing repository before making changes.
- Reuse existing services and infrastructure where possible.
- If the repository is empty, initialize the project structure described below.
- Implement incrementally.
- Add automated tests for each phase.
- Avoid unnecessary framework dependencies.
- Do not introduce multi-agent coordination until the single-agent runtime is functional.
- Maintain an implementation progress document in `PLAN.md`.
- Record major architecture decisions in `docs/adr/`.

## 3. Target Architecture

```text
Client
  |
API Gateway
  |
Agent Control Plane
  |-- Intent Understanding
  |-- Planner
  |-- Tool Router
  |-- Evaluator
  |-- Policy Engine
  |
Agent Runtime
  |-- Execution Engine
  |-- State Management
  |-- Checkpoint
  |-- Retry
  |-- Budget Management
  |
Tool Gateway
  |-- Tool Registry
  |-- Schema Validation
  |-- Authentication
  |-- Protocol Adapters
  |
Deterministic Microservices
  |-- Search Service
  |-- Profile Service
  |-- Inventory Service
  |-- Pricing Service
  |-- Metrics Service
  |-- Log Service
```

## 4. Technology Stack

Use the following defaults unless the repository already contains equivalent technologies:

- Python 3.12+
- FastAPI for external APIs
- gRPC or HTTP for internal service communication
- Pydantic for structured schemas
- PostgreSQL for durable execution state
- Redis for caching and distributed coordination
- OpenAI-compatible LLM provider interface
- OpenTelemetry for distributed tracing
- Prometheus for metrics
- Docker Compose for local development
- Pytest for automated tests

Keep the LLM provider replaceable.

## 5. Repository Structure

```text
agent-microservices/
├── gateway/
├── agent/
│   ├── planner/
│   ├── router/
│   ├── evaluator/
│   ├── runtime/
│   ├── policy/
│   └── memory/
├── tools/
│   ├── registry/
│   ├── adapters/
│   └── schemas/
├── services/
│   ├── search/
│   ├── profile/
│   ├── inventory/
│   ├── pricing/
│   ├── metrics/
│   └── logs/
├── infrastructure/
├── observability/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── evaluation/
│   └── load/
├── docs/
│   └── adr/
├── docker-compose.yml
├── README.md
└── PLAN.md
```

## Phase 1: Deterministic Microservices Baseline

Implement independent mock microservices:

- Search Service
- Profile Service
- Inventory Service
- Pricing Service

Each service must expose:

- Typed request and response schemas
- Health check endpoint
- Structured logging
- Request ID propagation
- Configurable simulated latency
- Configurable failure injection

Implement a traditional orchestration endpoint using a predefined workflow.

Acceptance criteria:

- Services run locally using Docker Compose.
- Integration tests pass.
- Traditional request execution is traceable end to end.
- Baseline latency and throughput can be measured.

## Phase 2: Tool Gateway and Registry

Convert existing service capabilities into discoverable Agent Tools.

Implement a ToolDefinition abstraction containing:

```text
name
description
input_schema
output_schema
service_endpoint
timeout
retry_policy
required_permissions
side_effect_level
idempotency_support
```

Implement:

- Tool registration
- Tool discovery
- Schema validation
- Tool execution
- Authentication and authorization hooks
- HTTP and gRPC adapter interfaces

Tool execution must never allow arbitrary code execution or unrestricted network access.

Acceptance criteria:

- Agent-compatible tool schemas can be generated automatically.
- Tools can be invoked independently.
- Invalid parameters are rejected before service execution.
- Tool failures return structured error responses.

## Phase 3: Agent Planner and Dynamic Routing

Implement an LLM provider abstraction and structured decision interface.

Supported actions:

```text
CALL_TOOL
CALL_TOOLS_PARALLEL
RESPOND
ASK_CLARIFICATION
REPLAN
ABORT
```

The Agent must choose actions based on:

- User intent
- Available tools
- Previous tool results
- Execution state
- Policy constraints
- Remaining execution budget

Implement an Agent execution loop:

```python
async def execute(request):
    state = await initialize(request)

    while not state.finished:
        budget.check(state)

        action = await planner.decide(state)

        policy.validate(action, state)

        result = await executor.execute(action, state)

        state = await state_store.update(state, result)

    return state.final_response
```

Enforce:

- Maximum execution steps
- Maximum token budget
- Execution deadline
- Tool allowlists
- Input and output validation
- Explicit termination conditions

Include a deterministic mock LLM provider for testing.

Acceptance criteria:

- Different user intents produce different tool execution paths.
- Independent tools can execute concurrently.
- Simple requests do not invoke unnecessary tools.
- Agent execution terminates within configured limits.

## Phase 4: Stateful Agent Runtime

Implement durable execution state.

State should include:

```text
execution_id
user_id
user_intent
status
current_step
execution_history
tool_results
token_usage
remaining_budget
deadline
final_response
state_version
```

Execution lifecycle:

```text
PENDING
  → PLANNING
  → EXECUTING
  → EVALUATING
  → COMPLETED
```

Additional states:

```text
WAITING_FOR_INPUT
RETRYING
FAILED
CANCELLED
```

Implement:

- Persistent checkpoints
- Crash recovery
- Optimistic concurrency control
- Idempotency keys
- Execution cancellation
- Exponential backoff with jitter
- Bounded retries
- Per-execution resource limits

Do not assume exactly-once execution. Use at-least-once delivery with idempotent operations where applicable.

Acceptance criteria:

- Interrupted executions can resume from durable checkpoints.
- Concurrent workers cannot silently overwrite execution state.
- Completed tool operations are not unnecessarily repeated.
- Cancelled executions stop scheduling new operations.

## Phase 5: Evaluation and Feedback Loop

Implement an Evaluator that determines whether execution results satisfy user intent.

Evaluation outcomes:

```text
SATISFIED
INSUFFICIENT_INFORMATION
INVALID_RESULT
CONFLICTING_EVIDENCE
POLICY_VIOLATION
```

Support:

- Deterministic validation
- LLM-as-a-Judge
- Evidence consistency checks
- Replanning
- Partial response generation
- Explicit uncertainty reporting

Deterministic policies must take precedence over LLM decisions.

Acceptance criteria:

- Agent can identify incomplete results.
- Agent can select alternative tools after recoverable failures.
- Agent does not fabricate missing tool results.
- Agent returns a partial answer when budgets are exhausted.

## Phase 6: Observability and Performance

Instrument every execution with distributed tracing.

Trace hierarchy:

```text
User Request
  ├── Intent Understanding
  ├── Planning Step 1
  ├── Tool Execution A
  ├── Tool Execution B
  ├── Evaluation
  ├── Planning Step 2
  └── Final Response
```

Collect:

Traditional metrics:

- QPS
- P50/P95/P99 latency
- Error rate
- Availability
- CPU and memory utilization

Agent-specific metrics:

- Task success rate
- Tool selection accuracy
- Tool invocation count
- Planning step count
- Token consumption
- Cost per successful task
- Replanning rate
- Budget exhaustion rate
- Unsupported claim rate

Implement load tests comparing:

1. Traditional static orchestration.
2. Agent dynamic orchestration.
3. Hybrid deterministic and agent routing.

## Phase 7: Hybrid Execution Architecture

Implement three execution modes:

- STATIC: deterministic workflow
- AGENT: dynamic LLM-driven orchestration
- HYBRID: deterministic fast path with Agent fallback

Implement an Intent Router that selects the execution mode according to request complexity and configured policies.

Prioritize deterministic execution for:

- Simple lookups
- Known workflows
- High-throughput endpoints
- Strict latency requirements
- Transactional operations

Use Agent execution for:

- Ambiguous requests
- Multi-service investigations
- Unstructured queries
- Dynamic workflows
- Root cause analysis

## Phase 8: Demonstration Use Cases

### Use Case A: Product Discovery

User request:

"Find a laptop under $1,500 that matches my preferences and is currently available."

The Agent dynamically coordinates:

- Profile Service
- Search Service
- Pricing Service
- Inventory Service

### Use Case B: Simulation Regression Investigation

User request:

"Why did simulation metrics regress by 10% compared with the previous run?"

Add mock services for:

- Simulation Metrics
- Configuration Comparison
- Log Search
- Data Quality Validation

The Agent should:

1. Retrieve baseline and current metrics.
2. Identify significant differences.
3. Compare configuration changes.
4. Investigate relevant logs.
5. Validate data quality.
6. Return evidence-backed hypotheses.
7. Clearly distinguish confirmed findings from speculation.

## Phase 9: Security and Reliability

Implement:

- Least-privilege tool permissions
- Prompt injection boundaries
- Untrusted tool output handling
- Sensitive information redaction
- Rate limiting
- Circuit breakers
- Bulkhead isolation
- Audit logging
- Human approval for high-impact operations

Never allow the LLM to bypass authorization, modify its own execution budget, or invoke unregistered tools.

## Implementation Strategy

Start with Phase 1 and Phase 2.

Deliver a working vertical slice before introducing additional infrastructure complexity.

For each phase:

1. Review existing code.
2. Identify required changes.
3. Implement the smallest functional version.
4. Add unit and integration tests.
5. Execute tests.
6. Document architectural decisions.
7. Update PLAN.md.

Continue autonomously through subsequent phases when acceptance criteria are met.

Do not stop after generating documentation or scaffolding. Produce executable code and validate it.

If a dependency or external credential is unavailable, implement a local mock and continue.

The final deliverable must include:

- Runnable source code
- Docker Compose environment
- Automated tests
- Architecture documentation
- Example API requests
- Benchmarking instructions
- Known limitations
- Remaining engineering tasks

Begin implementation now.