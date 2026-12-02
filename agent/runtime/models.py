from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from pydantic import Field
from services.models import Schema


class Limits(Schema):
    max_steps: int = Field(default=12, ge=1, le=50)
    max_tokens: int = Field(default=24000, ge=100, le=50000)
    deadline_seconds: float = Field(default=30, gt=0, le=120)
    max_tool_calls: int = Field(default=24, ge=1, le=100)


class ExecutionRequest(Schema):
    intent: str = Field(min_length=1, max_length=4000)
    mode: Literal["STATIC", "AGENT", "HYBRID", "SUPERVISOR"] = "AGENT"
    rollback_on_failure: bool = True
    use_memory: bool = True
    remember: bool = True
    background: bool = False
    max_price: float = Field(default=1500, gt=0)
    limits: Limits = Field(default_factory=Limits)


class ToolCall(Schema):
    name: str
    parameters: dict


class Action(Schema):
    type: Literal["CALL_TOOL", "CALL_TOOLS_PARALLEL", "RESPOND", "ASK_CLARIFICATION", "REPLAN", "ABORT", "DELEGATE", "RETURN"]
    compensate_on_failure: bool = False
    agent_role: Literal["search", "analysis", "operation"] | None = None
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
    active_agent: str = "single"
    memory_context: list[dict] = Field(default_factory=list, exclude=True)
    trace_headers: dict[str, str] = Field(default_factory=dict)
    rollback_on_failure: bool = True
    use_memory: bool = True
    remember: bool = True
    background: bool = False
    execution_permissions: list[str] | None = None
    evaluation_feedback: dict = Field(default_factory=dict)
    pending_action: Action | None = None
    approval_id: str | None = None
    replans: int = 0
    planner_failures: int = 0
    evaluation_replans: int = 0

    @property
    def remaining_budget(self):
        return {"steps": self.limits.max_steps - self.current_step,
                "tokens": self.limits.max_tokens - self.token_usage,
                "tool_calls": self.limits.max_tool_calls - self.tool_calls}

    @classmethod
    def new(cls, request, user_id):
        return cls(user_id=user_id, user_intent=request.intent, limits=request.limits, max_price=request.max_price,
                   active_agent="supervisor" if request.mode == "SUPERVISOR" else "single", background=request.background,
                   use_memory=request.use_memory, remember=request.remember, rollback_on_failure=request.rollback_on_failure,
                   deadline=datetime.now(timezone.utc) + timedelta(seconds=request.limits.deadline_seconds))


class BudgetExceeded(Exception):
    pass
