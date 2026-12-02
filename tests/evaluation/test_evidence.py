from agent.evaluator.core import Outcome, evaluate
from agent.runtime.models import ExecutionRequest, State


def test_missing_results_never_become_claims():
    state = State.new(ExecutionRequest(intent="find laptop"), "demo")
    outcome, response = evaluate(state)
    assert outcome == Outcome.INSUFFICIENT_INFORMATION
    assert "products" not in response
    assert response["uncertainties"]


def test_conflicting_quality_is_not_accepted():
    state = State.new(ExecutionRequest(intent="simulation regression"), "demo")
    state.tool_results = {name: {"ok": True, "data": {"findings": data}} for name, data in {
        "metrics": {"change_percent": -10}, "config": {"changed": {}}, "logs": {}, "quality": {"valid": False}}.items()}
    outcome, response = evaluate(state)
    assert outcome == Outcome.CONFLICTING_EVIDENCE
    assert "confirmed" not in response


async def test_judge_cannot_override_missing_evidence():
    from agent.evaluator.judge import evaluate_with_judge
    class OptimisticJudge:
        async def assess(self, intent, evidence):
            raise AssertionError("judge must not run when deterministic evidence fails")
    state = State.new(ExecutionRequest(intent="find laptop"), "demo")
    outcome, _ = await evaluate_with_judge(state, OptimisticJudge())
    assert outcome == Outcome.INSUFFICIENT_INFORMATION
