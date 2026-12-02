import asyncio
import json
import logging
import random
import time

import httpx
from jsonschema import ValidationError, validate
from pydantic import BaseModel

from observability.instrumentation import TOOLS, tracer
from observability.redaction import redact
from tools.registry.core import Principal, Registry


class ToolResult(BaseModel):
    tool: str
    ok: bool
    data: dict | None = None
    error: str | None = None
    retryable: bool = False
    attempts: int = 0


class ToolGateway:
    def __init__(self, registry: Registry, adapter, concurrency=16, breaker_threshold=5, cooldown=10, authorization_hook=None):
        self.registry, self.adapter = registry, adapter
        self.authorization_hook = authorization_hook
        self.bulkhead = asyncio.Semaphore(concurrency)
        self.failures = {}
        self.breaker_threshold, self.cooldown = breaker_threshold, cooldown

    async def invoke(self, name: str, parameters: dict, principal: Principal, key="", approval_check=None, _compensation=False) -> ToolResult:
        def result(**kw):
            value = ToolResult(tool=name, **kw)
            safe_name = name if name in self.registry._tools else "unknown"
            TOOLS.labels(safe_name, "ok" if value.ok else value.error).inc()
            logging.getLogger("framework.audit").info(json.dumps({"event": "tool_execution", "tool": safe_name,
                "principal": principal.user_id, "phase": "compensation" if _compensation else "forward", "outcome": "ok" if value.ok else value.error,
                "attempts": value.attempts}))
            return value
        try:
            tool = self.registry.get(name)
        except KeyError:
            return result(ok=False, error="UNKNOWN_TOOL")
        if _compensation:
            if not tool.compensation_endpoint or not key or not approval_check or not approval_check():
                return result(ok=False, error='COMPENSATION_NOT_AUTHORIZED')
            tool = tool.model_copy(update={'service_endpoint': tool.compensation_endpoint})
        if not tool.required_permissions <= principal.permissions:
            return result(ok=False, error="FORBIDDEN")
        if name in {"profile", "job", "storage"} and parameters.get("user_id") != principal.user_id:
            return result(ok=False, error="FORBIDDEN")
        if self.authorization_hook and not self.authorization_hook(tool, parameters, principal):
            return result(ok=False, error="FORBIDDEN")
        # High impact operations require an out-of-band approval subsystem, not an LLM boolean.
        if tool.side_effect_level == "high_impact" and not (approval_check and approval_check()):
            return result(ok=False, error="APPROVAL_REQUIRED")
        if tool.side_effect_level != "read" and tool.idempotency_support and not key:
            return result(ok=False, error="IDEMPOTENCY_KEY_REQUIRED")
        try:
            validate(parameters, tool.input_schema)
        except ValidationError:
            return result(ok=False, error="INVALID_INPUT")
        count, opened = self.failures.get(name, (0, 0))
        if not _compensation and count >= self.breaker_threshold and time.monotonic() - opened < self.cooldown:
            return result(ok=False, error="CIRCUIT_OPEN", retryable=True)
        attempts = tool.retry_policy.max_attempts if tool.side_effect_level == "read" or tool.idempotency_support else 1
        async with self.bulkhead:
            with tracer.start_as_current_span(f"tool.{name}"):
                for attempt in range(1, attempts + 1):
                    try:
                        async with asyncio.timeout(tool.timeout):
                            data = await self.adapter.execute(tool, parameters, key)
                        validate(data, tool.output_schema)
                        data = redact(data)
                        validate(data, tool.output_schema)
                        self.failures.pop(name, None)
                        return result(ok=True, data=data, attempts=attempt)
                    except ValidationError:
                        return result(ok=False, error="INVALID_OUTPUT", attempts=attempt)
                    except (httpx.HTTPError, TimeoutError, ValueError) as exc:
                        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {401, 403}:
                            return result(ok=False, error='FORBIDDEN', attempts=attempt)
                        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {400, 422}:
                            return result(ok=False, error='INVALID_INPUT', attempts=attempt)
                        retryable = not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code >= 500 or exc.response.status_code == 429
                        count += 1
                        self.failures[name] = (count, time.monotonic())
                        if not retryable or attempt == attempts:
                            return result(ok=False, error="UPSTREAM_FAILURE", retryable=retryable, attempts=attempt)
                        await asyncio.sleep(tool.retry_policy.base_delay * 2 ** (attempt - 1) * random.uniform(0.5, 1.5))
        raise AssertionError("unreachable")
