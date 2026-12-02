import asyncio
import hashlib
import json
from contextlib import suppress
from datetime import datetime, timezone
import httpx
from tools.registry.core import Principal

from agent.coordination.roles import SupervisorMock, scoped_principal
from agent.evaluator.core import Outcome, evaluate
from agent.memory.approvals import Approvals
from agent.memory.store import Conflict
from agent.runtime.models import BudgetExceeded
from agent.router.recovery import alternative
from agent.policy.engine import PolicyViolation, validate_action
from observability.instrumentation import OUTCOMES, STEPS, TOKENS, FALLBACKS, tracer

TERMINAL = {'COMPLETED', 'FAILED', 'CANCELLED', 'WAITING_FOR_INPUT', 'WAITING_FOR_APPROVAL'}


class Runtime:
    def __init__(self, gateway, provider, store, judge=None):
        self.gateway, self.provider, self.store, self.judge = gateway, provider, store, judge
        self.approvals = Approvals(store.engine)
        self.saga = store.saga

    async def assess(self, state, lease):
        if self.judge:
            return await self.judge.evaluate(state, checkpoint=lambda: self.store.save(state, lease))
        return evaluate(state)

    async def run(self, state, principal):
        if state.user_id != principal.user_id:
            raise PermissionError("execution ownership mismatch")
        if state.execution_permissions is None:
            state.execution_permissions = sorted(principal.permissions)
        if state.execution_permissions is not None:
            principal = Principal(principal.user_id, principal.permissions & frozenset(state.execution_permissions))
        recovery = self.saga.recovering(state)
        if state.status in TERMINAL and not (state.status in {'FAILED', 'CANCELLED'} and self.saga.rows(state)):
            return state
        lease = self.store.acquire(state)
        task = asyncio.current_task()
        lease_lost = False

        async def heartbeat():
            nonlocal lease_lost
            while True:
                await asyncio.sleep(self.store.lease_seconds / 3)
                try:
                    self.store.renew(state, lease)
                except Conflict:
                    lease_lost = True
                    task.cancel()
                    return

        renewer = asyncio.create_task(heartbeat())
        try:
            if recovery or state.status in {'FAILED', 'CANCELLED'}:
                if state.status != 'CANCELLED':
                    self.finish_partial(state, 'RECOVERING_FAILED_WORKFLOW')
                self.saga.begin(state, state.status)
                await self.saga.settle(state, self.gateway, principal, self.approvals)
                self.attach_recovery(state)
                self.store.save(state, lease)
                return state
            remaining = (state.deadline - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(remaining):
                while state.status not in TERMINAL:
                    latest = self.store.get(state.execution_id, principal.user_id)
                    if latest.status == 'CANCELLED':
                        return latest
                    scoped = scoped_principal(state, principal, self.gateway.registry)
                    if state.pending_action is not None:
                        action = state.pending_action
                    else:
                        if state.current_step >= state.limits.max_steps or state.token_usage >= state.limits.max_tokens:
                            self.finish_partial(state, 'BUDGET_EXHAUSTED')
                            break
                        state.status = 'PLANNING'
                        self.store.save(state, lease)
                        fallback = alternative(state, self.gateway.registry, scoped)
                        provider = self.provider
                        from agent.planner.providers import MockProvider
                        if state.active_agent == 'supervisor' and isinstance(provider, MockProvider):
                            provider = SupervisorMock()
                        snapshot = state.model_copy(deep=True)
                        if state.use_memory:
                            snapshot.memory_context = self.store.memory.recall(principal, state.user_intent)
                        schemas = [t.llm_schema() for t in self.gateway.registry.discover(scoped)]
                        reservation = provider.reserve_tokens(snapshot, schemas) if not fallback and hasattr(provider, 'reserve_tokens') else 0
                        if reservation > state.remaining_budget['tokens']:
                            raise BudgetExceeded('planner reservation exceeds budget')
                        # Durable precharge bounds unreported inference usage if a process dies mid-request.
                        state.token_usage += reservation
                        state.current_step += 1
                        STEPS.inc()
                        self.store.save(state, lease)
                        try:
                            with tracer.start_as_current_span('planning.' + state.active_agent):
                                action, tokens = (fallback, 0) if fallback else await provider.decide(snapshot, schemas)
                        except (httpx.HTTPError, ValueError) as error:
                            state.replans += 1
                            state.planner_failures += 1
                            state.evaluation_feedback = {'outcome': 'INVALID_RESULT', 'reason': 'PLANNER_RESPONSE_INVALID_OR_UNAVAILABLE',
                                'required_rules': ['DELEGATE requires agent_role search, analysis or operation',
                                                   'Other actions use agent_role null', 'Use only registered tools in current scope']}
                            if isinstance(error, httpx.HTTPStatusError):
                                state.evaluation_feedback['provider_http_status'] = error.response.status_code
                            state.execution_history.append({'planner_error': 'INVALID_OR_UNAVAILABLE', 'step': state.current_step})
                            if state.planner_failures > 3:
                                raise
                            self.store.save(state, lease)
                            continue
                        if fallback:
                            FALLBACKS.labels(fallback.calls[0].name).inc()
                            state.replans += 1
                            state.execution_history.append({'fallback': fallback.calls[0].name})
                        state.planner_failures = 0
                        if not isinstance(tokens, int) or tokens < 0:
                            raise ValueError('invalid token accounting')
                        state.token_usage += tokens - reservation
                        TOKENS.inc(tokens)
                        state.execution_history.append({'step': state.current_step, 'agent': state.active_agent, 'action': action.model_dump()})
                        if state.token_usage > state.limits.max_tokens:
                            self.finish_partial(state, 'TOKEN_BUDGET_EXHAUSTED')
                            break
                        validate_action(action, state, self.gateway.registry, scoped)
                        writes_planned = [self.gateway.registry.get(call.name) for call in action.calls
                                          if self.gateway.registry.get(call.name).side_effect_level != 'read']
                        action.compensate_on_failure = bool(state.rollback_on_failure and writes_planned)
                        if action.compensate_on_failure and any(not tool.compensation_endpoint for tool in writes_planned):
                            raise PolicyViolation('write lacks an approved compensation contract')
                        state.pending_action = action
                        # Reserve logical invocations before dispatch. Retries are separately bounded.
                        state.tool_calls += len(action.calls)
                        self.store.save(state, lease)
                    # On recovery recheck permissions, without charging logical calls twice.
                    check = state.model_copy(update={'tool_calls': state.tool_calls - len(action.calls)})
                    validate_action(action, check, self.gateway.registry, scoped)
                    writes = any(self.gateway.registry.get(c.name).side_effect_level != 'read' for c in action.calls)
                    if writes and not self.approvals.valid(state.approval_id, state, action):
                        if not state.approval_id:
                            state.approval_id = self.approvals.request(state, action)
                        state.status = 'WAITING_FOR_APPROVAL'
                        state.final_response = {'approval_id': state.approval_id, 'action': action.model_dump()}
                        self.store.save(state, lease)
                        break
                    state.status = 'EXECUTING'
                    self.store.save(state, lease)
                    if action.calls:
                        async def invoke(call):
                            fingerprint = hashlib.sha256(json.dumps(call.model_dump(), sort_keys=True).encode()).hexdigest()
                            if fingerprint in state.operations and state.operations[fingerprint]['ok']:
                                return call.name, fingerprint, state.operations[fingerprint]
                            key = f'{state.execution_id}:{fingerprint}'
                            reversible = action.compensate_on_failure and self.gateway.registry.get(call.name).side_effect_level != 'read'
                            if reversible:
                                self.saga.intent(state, action, call, key)
                            result = await self.gateway.invoke(call.name, call.parameters, scoped,
                                key,
                                approval_check=lambda: self.approvals.valid(state.approval_id, state, action))
                            if reversible and result.ok:
                                self.saga.applied(key, result.model_dump())
                            return call.name, fingerprint, result.model_dump()
                        tasks = [asyncio.create_task(invoke(call)) for call in action.calls]
                        try:
                            for done in asyncio.as_completed(tasks):
                                name, fingerprint, result = await done
                                state.operations[fingerprint] = result
                                state.tool_results[name] = result
                                self.store.save(state, lease)
                        finally:
                            for pending in tasks:
                                pending.cancel()
                            await asyncio.gather(*tasks, return_exceptions=True)
                        state.status = 'EVALUATING'
                        with tracer.start_as_current_span('evaluation'):
                            outcome, response = evaluate(state)
                        state.evaluation_feedback = {'outcome': outcome.value, 'uncertainties': response.get('uncertainties', [])}
                        state.execution_history.append({'evaluation': outcome.value})
                        state.approval_id = None
                    elif action.type == 'DELEGATE':
                        state.active_agent = action.agent_role
                        state.execution_history.append({'delegated_to': action.agent_role})
                    elif action.type == 'RETURN' or (action.type == 'RESPOND' and state.active_agent not in {'single', 'supervisor'}):
                        state.execution_history.append({'agent_return': state.active_agent, 'tools': list(state.tool_results)})
                        state.active_agent = 'supervisor'
                    elif action.type == 'ASK_CLARIFICATION':
                        state.status = 'WAITING_FOR_INPUT'
                        state.final_response = {'question': action.message}
                    elif action.type == 'RESPOND':
                        outcome, response = await self.assess(state, lease)
                        state.evaluation_feedback = {'outcome': outcome.value, 'uncertainties': response.get('uncertainties', [])}
                        if outcome == Outcome.SATISFIED:
                            state.final_response = {'evaluation': outcome.value, **response}
                            state.status = 'COMPLETED'
                        elif state.evaluation_replans < 3:
                            state.replans += 1
                            state.evaluation_replans += 1
                            state.execution_history.append({'replan': state.replans, 'reason': outcome.value})
                        else:
                            self.finish_partial(state, 'EVIDENCE_UNSATISFIED')
                    elif action.type == 'ABORT':
                        self.finish_partial(state, 'PLANNER_ABORTED')
                    elif action.type == 'REPLAN':
                        state.replans += 1
                    state.pending_action = None
                    self.store.save(state, lease)
        except BudgetExceeded:
            self.finish_partial(state, 'TOKEN_BUDGET_EXHAUSTED')
        except TimeoutError:
            self.finish_partial(state, 'DEADLINE_EXCEEDED')
        except PolicyViolation as exc:
            self.finish_partial(state, 'POLICY_VIOLATION')
            state.execution_history.append({'policy_error': str(exc)})
        except Conflict:
            return self.store.get(state.execution_id, principal.user_id)
        except asyncio.CancelledError:
            if lease_lost:
                return self.store.get(state.execution_id, principal.user_id)
            # Preserve the checkpoint for a queue worker to recover after interruption.
            raise
        except httpx.HTTPStatusError as error:
            self.finish_partial(state, 'LLM_RATE_LIMITED' if error.response.status_code == 429 else 'LLM_PROVIDER_ERROR')
        except ValueError:
            self.finish_partial(state, 'PLANNER_RESPONSE_INVALID')
        except Exception:
            self.finish_partial(state, 'PLANNER_OR_RUNTIME_FAILURE')
        finally:
            try:
                current = self.store.get(state.execution_id, principal.user_id)
                if not lease_lost and (current.status == 'CANCELLED' or state.status in {'FAILED', 'CANCELLED'}):
                    # A cancellation advances the version; preserve it while settling only
                    # already-approved reversals, never scheduling new forward actions.
                    if current.status == 'CANCELLED':
                        state.status = 'CANCELLED'
                        state.state_version = current.state_version
                    self.saga.begin(state, (state.final_response or {}).get('reason', state.status))
                    await self.saga.settle(state, self.gateway, principal, self.approvals)
                    self.attach_recovery(state)
                if not lease_lost:
                    self.store.save(state, lease)
            except Conflict:
                pass
            finally:
                renewer.cancel()
                with suppress(asyncio.CancelledError):
                    await renewer
                self.store.release(state, lease)
        OUTCOMES.labels(state.status).inc()
        return state

    def attach_recovery(self, state):
        report = self.saga.report(state)
        if report:
            if state.final_response is None:
                state.final_response = {}
            state.final_response['recovery'] = report
            if any(row['status'] in {'COMPENSATED', 'UNDO_PENDING', 'MANUAL_REQUIRED'} for row in report):
                state.final_response['evaluation'] = Outcome.INSUFFICIENT_INFORMATION.value
                message = 'Requested effects were reversed or require recovery verification after workflow failure.'
                uncertainties = state.final_response.setdefault('uncertainties', [])
                if message not in uncertainties:
                    uncertainties.append(message)
            for row in report:
                if row['status'] == 'COMPENSATED' and row['tool'] in state.final_response.get('evidence', {}):
                    state.final_response['evidence'][row['tool']] = {'status': 'compensated'}

    @staticmethod
    def finish_partial(state, reason):
        outcome, response = evaluate(state)
        state.status = 'FAILED'
        state.final_response = {'partial': True, 'reason': reason, 'evaluation': outcome.value, **response}
