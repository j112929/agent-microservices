import httpx
import pytest
from fastapi import FastAPI

from gateway.catalog import build_registry
from services.app import create_app
from tools.adapters.http import HTTPAdapter
from tools.gateway import ToolGateway
from tools.registry.core import Principal


@pytest.fixture
async def stack(tmp_path, monkeypatch):
    monkeypatch.setenv("SERVICE_DATABASE_URL", f"sqlite:///{tmp_path}/effects.db")
    apps = {name: create_app(name) for name in ("search", "profile", "inventory", "pricing", "metrics", "config", "logs", "quality", "index", "job", "storage", "metrics_archive", "logs_archive", "pricing_cache")}
    class RoutingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            return await httpx.ASGITransport(app=apps[request.url.host]).handle_async_request(request)
    async with httpx.AsyncClient(transport=RoutingTransport()) as client:
        registry = build_registry()
        principal = Principal("demo", frozenset(f"{n}:write" if n in {"job", "storage"} else f"{n}:read" for n in apps))
        yield ToolGateway(registry, HTTPAdapter(client)), principal
