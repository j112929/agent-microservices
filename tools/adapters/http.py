from typing import Protocol
import os

import httpx

from observability.instrumentation import headers
from tools.registry.core import ToolDefinition


class Adapter(Protocol):
    async def execute(self, tool: ToolDefinition, parameters: dict, idempotency_key: str) -> dict: ...


class GRPCAdapter(Protocol):
    """Extension contract; wire typed generated stubs before selecting gRPC."""
    async def execute(self, tool: ToolDefinition, parameters: dict, idempotency_key: str) -> dict: ...


class HTTPAdapter:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def execute(self, tool, parameters, idempotency_key):
        async with self.client.stream("POST", tool.service_endpoint, json=parameters,
                                      headers={**headers(), "idempotency-key": idempotency_key, "x-service-token": os.getenv("SERVICE_TOKEN", "")},
                                      timeout=tool.timeout, follow_redirects=False) as response:
            response.raise_for_status()
            payload = bytearray()
            async for chunk in response.aiter_bytes():
                payload.extend(chunk)
                if len(payload) > 1_048_576:
                    raise ValueError("tool response exceeds size limit")
            import json
            return json.loads(payload)
