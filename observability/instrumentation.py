import json
import logging
import os
import time
import uuid
from contextvars import ContextVar

from fastapi import Request
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import Counter, Histogram

request_id = ContextVar("request_id", default="")
tracer = trace.get_tracer("agent-microservices")
REQUESTS = Counter("framework_requests_total", "HTTP requests", ["service", "status"])
LATENCY = Histogram("framework_request_seconds", "HTTP latency", ["service"])
TOOLS = Counter("framework_tool_calls_total", "Tool calls", ["tool", "outcome"])
STEPS = Counter("framework_planning_steps_total", "Planning steps")
OUTCOMES = Counter("framework_executions_total", "Execution outcomes", ["status"])
TOKENS = Counter("framework_tokens_total", "Planner token usage")
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("framework")


def configure_tracing():
    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider = TracerProvider(resource=Resource.create({"service.name": os.getenv("SERVICE_NAME", "gateway")}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(provider)


def headers():
    result = {"x-request-id": request_id.get()}
    TraceContextTextMapPropagator().inject(result)
    return result


def instrument(app, service):
    @app.middleware("http")
    async def middleware(request: Request, call_next):
        incoming = request.headers.get("x-request-id", "")
        rid = incoming if incoming and len(incoming) <= 100 and incoming.isprintable() else str(uuid.uuid4())
        token = request_id.set(rid)
        start = time.monotonic()
        status = 500
        context = TraceContextTextMapPropagator().extract(dict(request.headers))
        try:
            with tracer.start_as_current_span(f"{service} {request.method} {request.url.path}", context=context):
                response = await call_next(request)
                status = response.status_code
                response.headers["x-request-id"] = rid
                return response
        finally:
            elapsed = time.monotonic() - start
            REQUESTS.labels(service, str(status)).inc()
            LATENCY.labels(service).observe(elapsed)
            log.info(json.dumps({"event": "request", "service": service, "request_id": rid,
                                 "path": request.url.path, "status": status, "seconds": elapsed}))
            request_id.reset(token)

MEMORY_RECALLS = Counter("framework_memory_recalls_total", "Memory retrievals", ["outcome"])
FALLBACKS = Counter("framework_fallbacks_total", "Policy-selected equivalent tool fallbacks", ["tool"])
COMPENSATIONS = Counter("framework_compensations_total", "Durable compensation results", ["status"])
