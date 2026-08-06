# Semantic Caching Layer for LLM APIs (Groq Edition)

A drop-in caching proxy for the Groq API. Detects semantically similar prompts
and serves cached responses instantly, cutting latency and cost on repeat queries.

## Quick start
```
cp .env.example .env   # fill in GROQ_API_KEY and OPENAI_API_KEY
docker-compose up --build
```

See PRD and Roadmap docs for full requirements and build sequencing.

## Load Testing

### Prerequisites

1. The full stack must be running before you start the load test:
   ```bash
   docker-compose up --build
   ```
   This starts the proxy (`:8000`), Redis (`:6379`), Prometheus (`:9090`), and Grafana (`:3000`).

2. Install Locust in your local environment (outside the container):
   ```bash
   pip install locust==2.32.3
   ```

### Running the load test

**Headless run** — 50 concurrent users, 5/s spawn rate, 2-minute duration (~2 400 requests):
```bash
locust -f load_test/locustfile.py \
       --host=http://localhost:8000 \
       --users=50 \
       --spawn-rate=5 \
       --run-time=2m \
       --headless \
       --csv=load_test/results/run
```

**Interactive web UI** — navigate to `http://localhost:8089` after starting:
```bash
locust -f load_test/locustfile.py --host=http://localhost:8000
```

The test sends a **3:1 mix** of repeated-pool prompts (to warm and exercise the cache)
and fully-unique prompts (guaranteed misses), for a realistic hit-rate convergence curve.

Per-request `X-Cache: HIT/MISS` outcomes are tracked via Locust's event system and
summarised in the console at run end. For per-request detail, add `--loglevel=DEBUG`.

### Results

> Fill in after executing a run against the live stack.

| Metric | Value |
|--------|-------|
| Total requests | |
| Hit rate (steady state) | |
| P50 latency — HIT | |
| P95 latency — HIT | |
| P99 latency — HIT | |
| P50 latency — MISS | |
| P95 latency — MISS | |
| P99 latency — MISS | |
| Estimated cost savings (USD) | |

Hit-rate convergence notes:
> _Describe how quickly the hit rate stabilised as the prompt pool warmed up._

Grafana dashboard: open `http://localhost:3000` and load the **Déjà Vu — Cache Overview** dashboard
to view real-time hit rate, latency percentiles, cost savings, and near-miss trends during the run.
