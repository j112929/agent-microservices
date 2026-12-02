def route(intent: str, requested: str):
    if requested != "HYBRID":
        return requested
    text = intent.lower()
    if any(t in text for t in ("laptop", "product", "笔记本", "商品")):
        return "STATIC"
    return "AGENT"
