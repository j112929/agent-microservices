from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from pydantic import Field
from services.models import Schema


class Limits(Schema):
    max_steps: int = Field(default=12, ge=1, le=50)
    max_tokens: int = Field(default=8000, ge=100, le=50000)
    deadline_seconds: float = Field(default=30, gt=0, le=120)
    max_tool_calls: int = Field(default=24, ge=1, le=100)


class ExecutionRequest(Schema):
    intent: str = Field(min_length=1, max_length=4000)
    mode: Literal["STATIC", "AGENT", "HYBRID"] = "AGENT"
    max_price: float = Field(default=1500, gt=0)
    limits: Limits = Field(default_factory=Limits)


class ToolCall(Schema):
    name: str
    parameters: dict


class Action(Schema):
    type: Literal["CALL_TOOL", "CALL_TOOLS_PARALLEL", "RESPOND", "ASK_CLARIFICATION", "REPLAN", "ABORT"]
    calls: list[ToolCall] = Field(default_factory=list, max_length=8)
    message: str = Field(default="", max_length=4000)


class State(Schema):
    execution_id: str = Field(default_factory=lambda: str(uuid4()))
    user_id: str
    user_intent: str
    status: str = "PENDING"
    current_step: int = 0
    execution_history: list[dict] = Field(default_factory=list)
    tool_results: dict[str, dict] = Field(default_factory=dict)
    operations: dict[str, dict] = Field(default_factory=dict)
    token_usage: int = 0
    tool_calls: int = 0
    limits: Limits
    max_price: float = 1500
    deadline: datetime
    final_response: dict | None = None
    state_version: int = 0

    @property
    def remaining_budget(self):
        return {"steps": self.limits.max_steps - self.current_step,
                "tokens": self.limits.max_tokens - self.token_usage,
                "tool_calls": self.limits.max_tool_calls - self.tool_calls}

    @classmethod
    def new(cls, request, user_id):
        return cls(user_id=user_id, user_intent=request.intent, limits=request.limits, max_price=request.max_price,
                   deadline=datetime.now(timezone.utc) + timedelta(seconds=request.limits.deadline_seconds))


class BudgetExceeded(Exception):
    pass
