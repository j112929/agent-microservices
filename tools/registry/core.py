from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RetryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    max_attempts: int = Field(default=2, ge=1, le=5)
    base_delay: float = Field(default=0.02, ge=0, le=10)


class ToolDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    description: str
    input_schema: dict
    output_schema: dict
    service_endpoint: str
    timeout: float = Field(default=2, gt=0, le=30)
    retry_policy: RetryPolicy = Field(default_factory=RetryPolicy)
    required_permissions: frozenset[str]
    side_effect_level: Literal["read", "write", "high_impact"] = "read"
    idempotency_support: bool = False
    fallback_for: str | None = None
    compensation_endpoint: str | None = None

    def llm_schema(self):
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                    "parameters": self.input_schema}}


@dataclass(frozen=True)
class Principal:
    user_id: str
    permissions: frozenset[str] = field(default_factory=frozenset)


class Registry:
    def __init__(self, allowed_endpoints: set[str]):
        self.allowed_endpoints = frozenset(allowed_endpoints)
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition):
        from jsonschema import Draft202012Validator
        if tool.name in self._tools:
            raise ValueError("duplicate tool")
        if tool.service_endpoint not in self.allowed_endpoints:
            raise ValueError("endpoint not allowlisted")
        Draft202012Validator.check_schema(tool.input_schema)
        Draft202012Validator.check_schema(tool.output_schema)
        if tool.compensation_endpoint and (tool.compensation_endpoint not in self.allowed_endpoints or not tool.idempotency_support):
            raise ValueError('compensation must be allowlisted and idempotent')
        if tool.fallback_for:
            base = self._tools.get(tool.fallback_for)
            if base is None or base.fallback_for or base.side_effect_level != 'read' or tool.side_effect_level != 'read':
                raise ValueError('fallbacks require a canonical read tool')
            if base.input_schema != tool.input_schema or base.output_schema != tool.output_schema or not base.required_permissions <= tool.required_permissions:
                raise ValueError('fallback schemas and permissions must match the canonical contract')
        self._tools[tool.name] = tool.model_copy(deep=True)

    def get(self, name):
        return self._tools[name].model_copy(deep=True)

    def discover(self, principal: Principal):
        return [t.model_copy(deep=True) for t in self._tools.values() if t.required_permissions <= principal.permissions]
