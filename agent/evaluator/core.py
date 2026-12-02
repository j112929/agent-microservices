from enum import StrEnum


class Outcome(StrEnum):
    SATISFIED = "SATISFIED"
    INSUFFICIENT_INFORMATION = "INSUFFICIENT_INFORMATION"
    INVALID_RESULT = "INVALID_RESULT"
    CONFLICTING_EVIDENCE = "CONFLICTING_EVIDENCE"
    POLICY_VIOLATION = "POLICY_VIOLATION"


def evaluate(state):
    """Evidence-backed rendering; planner text cannot become unsupported business facts."""
    results = state.tool_results
    evidence = {name: r["data"] for name, r in results.items() if r["ok"]}
    errors = {name: r["error"] for name, r in results.items() if not r["ok"]}
    response = {"evidence": evidence, "uncertainties": [f"{name}: {error}" for name, error in errors.items()]}
    intent = state.user_intent.lower()
    if any(t in intent for t in ("regress", "simulation", "回归", "仿真")):
        required = {"metrics", "config", "logs", "quality"}
        missing = required - evidence.keys()
        if not missing:
            m = evidence["metrics"]["findings"]
            if not evidence["quality"]["findings"].get("valid"):
                response["uncertainties"].append("Data quality check failed; regression attribution is unreliable.")
                return Outcome.CONFLICTING_EVIDENCE, response
            response["confirmed"] = {"change_percent": m["change_percent"], "configuration_changes": evidence["config"]["findings"]["changed"]}
            response["hypotheses"] = [{"statement": "Solver tolerance change may explain the regression; a controlled rerun is required.",
                                      "sources": ["metrics", "config", "logs"], "confirmed": False}]
    elif any(t in intent for t in ("laptop", "product", "笔记本", "商品")):
        required = {"profile", "search"}
        products = evidence.get("search", {}).get("products", [])
        if products:
            required |= {"pricing", "inventory"}
        missing = required - evidence.keys()
        if not missing:
            prices, available = evidence.get("pricing", {}).get("prices", {}), evidence.get("inventory", {}).get("available", {})
            if any(p["id"] not in prices or p["id"] not in available for p in products):
                response["uncertainties"].append("Pricing or availability evidence is missing for some products.")
                return Outcome.INSUFFICIENT_INFORMATION, response
            selected = [dict(p, price=prices[p["id"]]) for p in products if available[p["id"]] and prices[p["id"]] <= state.max_price]
            preferences = set(evidence["profile"]["preferences"])
            selected.sort(key=lambda p: -len(preferences & set(p["tags"])))
            response["products"] = selected
    else:
        missing = {"profile"} - evidence.keys()
    if missing:
        response["uncertainties"].append("Missing evidence: " + ", ".join(sorted(missing)))
        return Outcome.INSUFFICIENT_INFORMATION, response
    return Outcome.SATISFIED, response
