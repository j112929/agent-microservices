from tools.registry.core import Principal


async def test_validation_precedes_execution(stack):
    gateway, principal = stack
    assert (await gateway.invoke("search", {"query": "laptop", "evil": "x"}, principal)).error == "INVALID_INPUT"
    assert (await gateway.invoke("search", {"query": "laptop"}, Principal("nobody"))).error == "FORBIDDEN"
    assert (await gateway.invoke("http://attacker", {}, principal)).error == "UNKNOWN_TOOL"


async def test_discovery_and_endpoint_boundary(stack):
    gateway, principal = stack
    assert gateway.registry.discover(Principal("nobody")) == []
    tool = gateway.registry.get("search")
    assert tool.llm_schema()["function"]["parameters"]["additionalProperties"] is False
    import pytest
    with pytest.raises(ValueError, match="allowlisted"):
        gateway.registry.register(tool.model_copy(update={"name": "evil", "service_endpoint": "http://169.254.169.254"}))
