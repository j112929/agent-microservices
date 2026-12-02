import asyncio


async def product_workflow(gateway, principal, query, max_price=1500):
    profile, search = await asyncio.gather(
        gateway.invoke("profile", {"user_id": principal.user_id}, principal),
        gateway.invoke("search", {"query": query, "max_price": max_price}, principal),
    )
    evidence = [profile, search]
    if not profile.ok or not search.ok:
        return {"status": "partial", "products": [], "evidence": [r.model_dump() for r in evidence]}
    products = search.data["products"]
    if products:
        ids = {"product_ids": [p["id"] for p in products]}
        pricing, inventory = await asyncio.gather(gateway.invoke("pricing", ids, principal), gateway.invoke("inventory", ids, principal))
        evidence.extend([pricing, inventory])
        if not pricing.ok or not inventory.ok:
            return {"status": "partial", "products": [], "evidence": [r.model_dump() for r in evidence]}
        products = [dict(p, price=pricing.data["prices"][p["id"]]) for p in products
                    if inventory.data["available"].get(p["id"]) and p["id"] in pricing.data["prices"]
                    and pricing.data["prices"][p["id"]] <= max_price]
        preferences = profile.data["preferences"]
        products.sort(key=lambda p: -len(set(p["tags"]) & set(preferences)))
    return {"status": "completed", "products": products, "evidence": [r.model_dump() for r in evidence]}
