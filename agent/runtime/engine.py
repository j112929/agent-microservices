import asyncio
import hashlib
import json
from datetime import datetime, timezone

from agent.evaluator.core import Outcome, evaluate
from agent.memory.store import Conflict
from agent.runtime.models import BudgetExceeded
from agent.policy.engine import PolicyViolation, validate_action
from observability.instrumentation import OUTCOMES, STEPS, TOKENS, tracer

TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "WAITING_FOR_INPUT"}


class Runtime:
    def __init__(self, gateway, provider, store):
        self.gateway, self.provider, self.store = gateway, provider, store

    async def run(self, state, principal):
        if state.status in TERMINAL:
            return state
        lease = self.store.acquire(state)
        try:
            remaining = (state.deadline - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(remaining):
                while state.status not in TERMINAL:
                    latest = self.store.get(state.execution_id, principal.user_id)
                    if latest.status == "CANCELLED":
                        return latest
                    if state.current_step >= state.limits.max_steps or state.token_usage >= state.limits.max_tokens:
                        self.finish_partial(state, "BUDGET_EXHAUSTED")
                        break
                    state.status = "PLANNING"
                    self.store.save(state, lease)
                    with tracer.start_as_current_span("planning"):
                        action, tokens = await self.provider.decide(state.model_copy(deep=True), [t.llm_schema() for t in self.gateway.registry.discover(principal)])
                    if not isinstance(tokens, int) or tokens < 0:
                        raise ValueError("invalid token accounting")
                    state.token_usage += tokens
                    TOKENS.inc(tokens)
                    state.current_step += 1
                    STEPS.inc()
                    state.execution_history.append({"step": state.current_step, "action": action.model_dump()})
                    if state.token_usage > state.limits.max_tokens:
                        self.finish_partial(state, "TOKEN_BUDGET_EXHAUSTED")
                        break
                    validate_action(action, state, self.gateway.registry, principal)
                    state.status = "EXECUTING"
                    self.store.save(state, lease)
                    if action.calls:
                        async def invoke(call):
                            fingerprint = hashlib.sha256(json.dumps(call.model_dump(), sort_keys=True).encode()).hexdigest()
                            if fingerprint in state.operations and state.operations[fingerprint]["ok"]:
                                return call.name, fingerprint, state.operations[fingerprint]
                            state.tool_calls += 1
                            result = await self.gateway.invoke(call.name, call.parameters, principal, f"{state.execution_id}:{fingerprint}")
                            return call.name, fingerprint, result.model_dump()
                        # Each successful result is checkpointed before the next planner step.
                        results = await asyncio.gather(*(invoke(call) for call in action.calls))
                        for name, fingerprint, result in results:
                            state.operations[fingerprint] = result
                            state.tool_results[name] = result
                            self.store.save(state, lease)
                        state.status = "EVALUATING"
                        with tracer.start_as_current_span("evaluation"):
                            outcome, _ = evaluate(state)
                        state.execution_history.append({"evaluation": outcome.value})
                    elif action.type == "ASK_CLARIFICATION":
                        state.status = "WAITING_FOR_INPUT"
                        state.final_response = {"question": action.message}
                    elif action.type == "RESPOND":
                        with tracer.start_as_current_span("evaluation"):
                            outcome, response = evaluate(state)
                        state.final_response = {"evaluation": outcome.value, **response}
                        state.status = "COMPLETED" if outcome == Outcome.SATISFIED else "FAILED"
                    elif action.type == "ABORT":
                        self.finish_partial(state, "PLANNER_ABORTED")
                    # REPLAN consumes a step; it cannot reset the limits.
                    self.store.save(state, lease)
        except BudgetExceeded:
            self.finish_partial(state, "TOKEN_BUDGET_EXHAUSTED")
        except TimeoutError:
            self.finish_partial(state, "DEADLINE_EXCEEDED")
        except PolicyViolation as exc:
            self.finish_partial(state, "POLICY_VIOLATION")
            state.execution_history.append({"policy_error": str(exc)})
        except Conflict:
            return self.store.get(state.execution_id, principal.user_id)
        except Exception:
            self.finish_partial(state, "PLANNER_OR_RUNTIME_FAILURE")
        finally:
            try:
                current = self.store.get(state.execution_id, principal.user_id)
                if current.status != "CANCELLED":
                    self.store.save(state, lease)
            except Conflict:
                pass
            self.store.release(state, lease)
        OUTCOMES.labels(state.status).inc()
        return state

    @staticmethod
    def finish_partial(state, reason):
        outcome, response = evaluate(state)
        state.status = "FAILED"
        state.final_response = {"partial": True, "reason": reason, "evaluation": outcome.value, **response}
