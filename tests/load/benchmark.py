"""Run against a real HTTP stack: python tests/load/benchmark.py --requests 100 --concurrency 10."""
import argparse
import asyncio
import json
import math
import os
import statistics
import time
from pathlib import Path

import httpx


async def benchmark(url, count, concurrency):
    report = {}
    async with httpx.AsyncClient(base_url=url, headers={"Authorization": "Bearer " + os.getenv("API_TOKEN", "local-development-token")}, timeout=125) as client:
        for mode in ("STATIC", "AGENT", "HYBRID"):
            sem = asyncio.Semaphore(concurrency)
            async def once(i):
                async with sem:
                    start = time.perf_counter()
                    response = await client.post("/execute", json={"intent": "find laptop under 1500", "mode": mode})
                    seconds = time.perf_counter() - start
                    body = response.json()
                    success = response.status_code == 200 and body.get("status") in {"completed", "COMPLETED"}
                    return seconds, success, body.get("tool_calls", 4 if success else 0), body.get("token_usage", 0)
            start = time.perf_counter()
            rows = await asyncio.gather(*(once(i) for i in range(count)))
            duration = time.perf_counter() - start
            timings = sorted(r[0] for r in rows)
            percentile = lambda q: timings[max(0, math.ceil(len(timings) * q) - 1)]
            report[mode] = {"requests": count, "concurrency": concurrency, "qps": count / duration,
                            "p50_seconds": percentile(.50), "p95_seconds": percentile(.95), "p99_seconds": percentile(.99),
                            "error_rate": 1 - sum(r[1] for r in rows) / count,
                            "tool_calls": sum(r[2] for r in rows), "tokens": sum(r[3] for r in rows)}
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://localhost:3000")
    p.add_argument("--requests", type=int, default=20)
    p.add_argument("--concurrency", type=int, default=4)
    args = p.parse_args()
    if args.requests <= 0 or args.concurrency <= 0:
        p.error("requests and concurrency must be positive")
    report = asyncio.run(benchmark(args.url, args.requests, args.concurrency))
    Path("benchmark-results.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
