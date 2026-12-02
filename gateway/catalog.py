import os

from services.models import (SearchRequest, SearchResponse, ProfileRequest, ProfileResponse,
                             ProductsRequest, InventoryResponse, PricingResponse, RunRequest, EvidenceResponse, OperationRequest, OperationResponse)
from tools.registry.core import Registry, ToolDefinition

DEFINITIONS = {
    "index": ("Search the independent product index when search is unavailable", SearchRequest, SearchResponse),
    "job": ("Submit a simulation rerun job; requires human approval", OperationRequest, OperationResponse),
    "storage": ("Store a task artifact; requires human approval", OperationRequest, OperationResponse),
    "search": ("Find products matching query and price limit", SearchRequest, SearchResponse),
    "profile": ("Get user product preferences", ProfileRequest, ProfileResponse),
    "inventory": ("Check product availability", ProductsRequest, InventoryResponse),
    "pricing": ("Get current prices", ProductsRequest, PricingResponse),
    "metrics": ("Compare simulation scores", RunRequest, EvidenceResponse),
    "config": ("Compare simulation configuration", RunRequest, EvidenceResponse),
    "logs": ("Search simulation warnings", RunRequest, EvidenceResponse),
    "quality": ("Validate simulation data quality", RunRequest, EvidenceResponse),
}


def build_registry():
    endpoints = {name: os.getenv(f"{name.upper()}_URL", f"http://{name}:8100") + "/execute" for name in DEFINITIONS}
    registry = Registry(set(endpoints.values()))
    for name, (description, input_type, output_type) in DEFINITIONS.items():
        registry.register(ToolDefinition(name=name, description=description, input_schema=input_type.model_json_schema(),
                                        output_schema=output_type.model_json_schema(), service_endpoint=endpoints[name],
                                        required_permissions=frozenset({f"{name}:write" if name in {"job", "storage"} else f"{name}:read"}),
                                        side_effect_level="high_impact" if name in {"job", "storage"} else "read", idempotency_support=True))
    return registry
