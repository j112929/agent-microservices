"""Real-network acceptance checks; exits nonzero on failures."""
import json
import os
import time
from pathlib import Path

import httpx


def main():
    with httpx.Client(base_url="http://localhost:3000", headers={"Authorization": "Bearer " + os.getenv("API_TOKEN", "local-development-token")}, timeout=35) as client:
        for attempt in range(60):
            try:
                if client.get("/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(.5)
        else:
            raise RuntimeError("gateway did not become ready")
        for mode in ("STATIC", "AGENT", "HYBRID"):
            r = client.post("/execute", json={"intent": "find laptop", "mode": mode}, headers={"x-request-id": "smoke-product"})
            r.raise_for_status()
            result = r.json()
            assert result["status"] in {"completed", "COMPLETED"}, result
            products = result.get("products", result.get("final_response", {}).get("products"))
            assert products[0]["id"] == "laptop-1", result
            assert r.headers["x-request-id"] == "smoke-product"
            print(f"{mode}: product discovery passed")
        key = "smoke-" + str(time.time_ns())
        response = client.post("/execute", json={"intent": "simulation regression"}, headers={"idempotency-key": key})
        response.raise_for_status()
        result = response.json()
        assert result["status"] == "COMPLETED", result
        assert result["final_response"]["confirmed"]["change_percent"] == -10
        assert result["final_response"]["hypotheses"][0]["confirmed"] is False
        again = client.post("/execute", json={"intent": "simulation regression"}, headers={"idempotency-key": key})
        assert again.json()["execution_id"] == result["execution_id"]
        conflict = client.post("/execute", json={"intent": "profile"}, headers={"idempotency-key": key})
        assert conflict.status_code == 409
        saved = client.get("/executions/" + result["execution_id"])
        assert saved.json()["status"] == "COMPLETED"
        Path("/tmp/agent-smoke-execution.json").write_text(json.dumps({"execution_id": result["execution_id"]}))
        assert "framework_tool_calls_total" in client.get("/metrics").text
        print("Regression evidence, idempotency, conflict, durable state, metrics: passed")


if __name__ == "__main__":
    main()
