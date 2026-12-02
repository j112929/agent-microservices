import httpx
import pytest
from fastapi import FastAPI

from gateway.catalog import build_registry
from services.app import create_app
from tools.adapters.http import HTTPAdapter
from tools.gateway import ToolGateway
from tools.registry.core import Principal


@pytest.fixture
async def stack():
    apps = {name: create_app(name) for name in ("search", "profile", "inventory", "pricing", "metrics", "config", "logs", "quality")}
    class RoutingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            return await httpx.ASGITransport(app=apps[request.url.host]).handle_async_request(request)
    async with httpx.AsyncClient(transport=RoutingTransport()) as client:
        registry = build_registry()
        principal = Principal("demo", frozenset(f"{n}:read" for n in apps))
        yield ToolGateway(registry, HTTPAdapter(client)), principal
