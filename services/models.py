from pydantic import BaseModel, ConfigDict, Field


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchRequest(Schema):
    query: str = Field(min_length=1, max_length=500)
    max_price: float = Field(default=1500, gt=0)


class Product(Schema):
    id: str
    name: str
    price: float
    tags: list[str]


class SearchResponse(Schema):
    products: list[Product]


class ProfileRequest(Schema):
    user_id: str = Field(min_length=1, max_length=100)


class ProfileResponse(Schema):
    user_id: str
    preferences: list[str]


class ProductsRequest(Schema):
    product_ids: list[str] = Field(min_length=1, max_length=100)


class InventoryResponse(Schema):
    available: dict[str, bool]


class PricingResponse(Schema):
    prices: dict[str, float]


class RunRequest(Schema):
    baseline: str = "previous"
    current: str = "latest"


class EvidenceResponse(Schema):
    source: str
    findings: dict


CATALOG = [
    Product(id="laptop-1", name="Atlas Air", price=1199, tags=["lightweight", "battery"]),
    Product(id="laptop-2", name="Forge Pro", price=1499, tags=["performance"]),
    Product(id="laptop-3", name="Titan Studio", price=2199, tags=["performance"]),
]


class OperationRequest(Schema):
    user_id: str = Field(min_length=1, max_length=100)
    task: str = Field(min_length=1, max_length=1000)


class OperationResponse(Schema):
    operation_id: str
    status: str
    task: str
