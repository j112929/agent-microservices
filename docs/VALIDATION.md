# Validation record

Date: 2026-12-02. Python 3.12.14. All data and planner decisions are synthetic.

- Automated suite: 27 passing unit, integration and evidence evaluation tests.
- Real HTTP: independent service processes, real PostgreSQL 16 in Docker.
- Product discovery: STATIC, AGENT and HYBRID return the in-stock laptop.
- Simulation investigation: observed -10% change; causal explanation remains a hypothesis.
- Real PostgreSQL: durable readback, duplicate-key reuse, mismatched-key conflict,
  and completed state retained after all application processes restarted.
- Jaeger: 9 service names registered; a product trace includes gateway, profile,
  search, inventory and pricing under the same trace ID (28 spans).
- Metrics endpoint exposes tool invocation and request series.
- Compose configuration validates. A full application image was built with a
  temporary build-secret CA mount because this environment uses a TLS proxy.
- Running the entire Compose stack was blocked by this machine's 8GB root disk
  and Docker VFS copy amplification. Failed containers and task build images were
  removed; database volumes were retained. The verified running setup uses
  `infrastructure/local.py` plus PostgreSQL and Jaeger containers. Full all-container
  acceptance on a normal overlayfs Docker host remains to be verified.

## Local sample benchmark

20 requests per mode, concurrency 4, warm processes, mock planner, PostgreSQL.

| Mode | QPS | P50 (ms) | P95 (ms) | P99 (ms) | Errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| STATIC | 39.1 | 78.8 | 183.2 | 184.4 | 0% |
| AGENT | 15.5 | 223.6 | 378.8 | 384.1 | 0% |
| HYBRID | 46.8 | 84.3 | 97.4 | 98.4 | 0% |

These small sequential samples are a smoke benchmark, not a statistically controlled
capacity or latency claim. AGENT performs database checkpoints and mock planning;
no real inference latency or token cost is included. Every product request used
four tools. Raw results are in `benchmark-local.json`.
