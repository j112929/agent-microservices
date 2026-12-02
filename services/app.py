import asyncio
import os
import hmac
import random

from fastapi import Depends, FastAPI, HTTPException, Header
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response

from observability.instrumentation import configure_tracing, instrument
from services.models import (CATALOG, EvidenceResponse, InventoryResponse, PricingResponse,
                             ProductsRequest, ProfileRequest, ProfileResponse, RunRequest,
                             SearchRequest, SearchResponse, OperationRequest, OperationResponse)


def create_app(kind: str, latency_ms: float | None = None, failure_rate: float | None = None):
    if kind not in {"search", "profile", "inventory", "pricing", "metrics", "config", "logs", "quality", "index", "job", "storage", "metrics_archive", "logs_archive", "pricing_cache"}:
        raise ValueError("unknown service")
    delay = float(os.getenv("SIMULATED_LATENCY_MS", "0")) if latency_ms is None else latency_ms
    failures = float(os.getenv("FAILURE_RATE", "0")) if failure_rate is None else failure_rate
    if delay < 0 or not 0 <= failures <= 1:
        raise ValueError("invalid simulation settings")
    app = FastAPI(title=f"{kind} service")
    instrument(app, kind)

    @app.get("/health")
    async def health():
        return {"status": "ok", "service": kind}

    @app.get("/metrics")
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    async def simulation(x_service_token: str = Header(default="")):
        expected = os.getenv("SERVICE_TOKEN")
        if expected and not hmac.compare_digest(x_service_token, expected):
            raise HTTPException(401, "invalid internal service credential")
        await asyncio.sleep(delay / 1000)
        if random.random() < failures:
            raise HTTPException(503, detail={"code": "SIMULATED_FAILURE", "retryable": True})

    if kind in {"search", "index"}:
        @app.post("/execute", response_model=SearchResponse, dependencies=[Depends(simulation)])
        async def search(body: SearchRequest):
            terms = body.query.lower().split()
            return SearchResponse(products=[p for p in CATALOG if p.price <= body.max_price and
                                  ("laptop" in terms or any(t in (p.name + " " + " ".join(p.tags)).lower() for t in terms))])
    elif kind in {"job", "storage"}:
        from services.operations import Operations
        operations = Operations()
        @app.post("/execute", response_model=OperationResponse, dependencies=[Depends(simulation)])
        async def operation(body: OperationRequest, idempotency_key: str = Header(default="")):
            return operations.execute(kind, body, idempotency_key)
        @app.post('/compensate', response_model=OperationResponse, dependencies=[Depends(simulation)])
        async def compensate(body: OperationRequest, idempotency_key: str = Header(default='')):
            return operations.compensate(kind, body, idempotency_key)
    elif kind == "profile":
        @app.post("/execute", response_model=ProfileResponse, dependencies=[Depends(simulation)])
        async def profile(body: ProfileRequest):
            return ProfileResponse(user_id=body.user_id, preferences=["lightweight", "battery"])
    elif kind == "inventory":
        @app.post("/execute", response_model=InventoryResponse, dependencies=[Depends(simulation)])
        async def inventory(body: ProductsRequest):
            return InventoryResponse(available={pid: pid == "laptop-1" for pid in body.product_ids})
    elif kind in {"pricing", "pricing_cache"}:
        @app.post("/execute", response_model=PricingResponse, dependencies=[Depends(simulation)])
        async def pricing(body: ProductsRequest):
            return PricingResponse(prices={p.id: p.price for p in CATALOG if p.id in body.product_ids})
    else:
        @app.post("/execute", response_model=EvidenceResponse, dependencies=[Depends(simulation)])
        async def evidence(body: RunRequest):
            findings = {
                "metrics": {"baseline_score": 100, "current_score": 90, "change_percent": -10},
                "config": {"changed": {"solver_tolerance": {"before": 0.001, "after": 0.01}}},
                "logs": {"warnings": ["solver convergence warning increased after configuration change"]},
                "quality": {"valid": True, "missing_ratio": 0.0},
            }
            canonical = {"metrics_archive": "metrics", "logs_archive": "logs"}.get(kind, kind)
            return EvidenceResponse(source=kind, findings={"baseline": body.baseline, "current": body.current, **findings[canonical]})
    return app


configure_tracing()
app = create_app(os.getenv("SERVICE_NAME", "search"))
