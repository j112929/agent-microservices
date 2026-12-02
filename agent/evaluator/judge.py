"""Optional advisory judge. Deterministic failure can never be upgraded by an LLM."""
from typing import Protocol

from agent.evaluator.core import Outcome, evaluate


class Judge(Protocol):
    async def assess(self, intent: str, evidence: dict) -> Outcome: ...


async def evaluate_with_judge(state, judge: Judge):
    deterministic, response = evaluate(state)
    if deterministic != Outcome.SATISFIED:
        return deterministic, response
    try:
        opinion = Outcome(await judge.assess(state.user_intent, response["evidence"]))
    except Exception:
        response["uncertainties"].append("Optional judge unavailable; deterministic evidence validation passed.")
        return deterministic, response
    if opinion != Outcome.SATISFIED:
        response["uncertainties"].append("Advisory judge requested further investigation: " + opinion.value)
    return opinion, response
