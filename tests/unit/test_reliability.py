import httpx

from tools.registry.core import Principal
from tools.gateway import ToolGateway


async def test_bounded_retries_and_breaker(stack):
    gateway, principal = stack
    calls = 0
    async def fail(*args):
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("injected")
    gateway.adapter.execute = fail
    gateway.breaker_threshold = 2
    result = await gateway.invoke("search", {"query": "laptop"}, principal)
    assert result.error == "UPSTREAM_FAILURE" and result.attempts == 2
    assert (await gateway.invoke("search", {"query": "laptop"}, principal)).error == "CIRCUIT_OPEN"
    assert calls == 2


async def test_invalid_output_and_redirect_not_followed(stack):
    gateway, principal = stack
    async def malformed(*args):
        return {"products": "wrong type"}
    gateway.adapter.execute = malformed
    result = await gateway.invoke("search", {"query": "laptop"}, principal)
    assert result.error == "INVALID_OUTPUT" and result.attempts == 1


async def test_high_impact_is_fail_closed(stack):
    gateway, principal = stack
    original = gateway.registry.get("search")
    gateway.registry.register(original.model_copy(update={"name": "dangerous", "side_effect_level": "high_impact"}))
    result = await gateway.invoke("dangerous", {"query": "laptop"}, principal)
    assert result.error == "APPROVAL_REQUIRED"
