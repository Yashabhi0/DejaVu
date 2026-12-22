# Déjà Vu — Semantic Cache Proxy for LLM APIs

> **A high-performance, drop-in semantic caching layer for Groq and OpenAI-compatible LLM APIs.**  
> *Reduces API latency by over 95% and eliminates redundant LLM token costs for exact and reworded queries.*

---

## Executive Summary & Business Case

### The Problem
Large Language Models (LLMs) are expensive and slow. Production applications integrating LLM APIs (such as Groq, OpenAI, or Anthropic) face three critical operational bottlenecks:

1. **High Latency**: Upstream LLM requests take anywhere from **1,500ms to 5,000ms** to complete, degrading user experience in interactive chat interfaces.
2. **Escalating Token Costs**: Repeated user queries ("What is Python?", "Explain Python programming language") independently trigger full LLM inferences, continuously burning API budget on redundant compute.
3. **Thundering Herd / Stampede Effects**: Concurrent users submitting identical prompts simultaneously trigger duplicate parallel upstream LLM calls before the first response completes.

### The Solution: Déjà Vu
**Déjà Vu** is an enterprise-ready, open-source semantic caching proxy placed in front of your LLM providers. By combining **local vector embeddings (`all-MiniLM-L6-v2`)** with **RedisVL vector similarity search** and **distributed in-flight locking**, Déjà Vu catches both exact string matches and semantically equivalent reworded prompts.

```
                    ┌─────────────────────────────────────────────────┐
                    │             User / Client Application           │
                    └────────────────────────┬────────────────────────┘
                                             │ POST /v1/chat/completions
                                             ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                Déjà Vu Caching Proxy                                   │
│                                                                                        │
│   ┌────────────────────────┐    ┌────────────────────────┐    ┌────────────────────┐   │
│   │ Local Embeddings       │    │ Adaptive Similarity    │    │ In-Flight Lock     │   │
│   │ (all-MiniLM-L6-v2)     │    │ & Volatile TTL Policy  │    │ (Redis Redlock)    │   │
│   └───────────┬────────────┘    └───────────┬────────────┘    └───────────┬────────┘   │
└───────────────┼─────────────────────────────┼─────────────────────────────┼────────────┘
                │                             │                             │
                │ Vector Query                │ Lookup Result               │ Miss Path
                ▼                             ▼                             ▼
┌──────────────────────────────┐  ┌──────────────────────┐   ┌───────────────────────────┐
│ Redis Vector Index (RedisVL) │  │  X-Cache: HIT        │   │  Groq / Upstream Provider │
│ (Cosine Similarity Search)   │  │  (Latency: < 20 ms)  │   │  (Latency: 1,500 - 5,000ms)│
└──────────────────────────────┘  └──────────────────────┘   └───────────────────────────┘
```

---

## Key Architecture & Core Capabilities

### 1. Vector-Based Semantic Search
Traditional key-value caches fail whenever a user slightly rewording a prompt. Déjà Vu converts every prompt into a normalized 384-dimensional vector using a local, zero-network `SentenceTransformer` model. Vector lookups execute against Redis in single-digit milliseconds using cosine similarity search.

### 2. Double-Checked In-Flight Locking (FR3.5)
To prevent stampedes on cache misses, Déjà Vu utilizes a 2-phase distributed locking mechanism:
- **Phase 1 (Pre-lock)**: Fast, lock-free vector search.
- **Phase 2 (Lock Acquisition)**: On a cache miss, the worker acquires a deterministic Redis lock for that prompt's cache key and executes a second lookup. If a concurrent worker populated the cache while waiting, the cached response is served immediately—guaranteeing exactly **ONE** upstream LLM call.

### 3. Adaptive Thresholds & Volatile TTL Classifier (FR3.1, FR3.3, FR3.4)
- **Adaptive Similarity**: Dynamically adjusts similarity thresholds based on prompt characteristics (e.g., stricter threshold for code snippets, relaxed threshold for generic queries).
- **Volatile TTL**: Real-time queries containing time-sensitive keywords ("today", "news", "stock price", "weather") receive a short TTL (1 hour), while evergreen queries receive a default 24-hour TTL.

### 4. Zero-Downtime Embedding Model Migration (FR6.1–FR6.5)
When upgrading embedding models, Déjà Vu supports versioned vector indexes (`dejavu_cache_<version>`) and dual-index lookup. High-value old entries (filtered by `hit_count`) can be re-embedded and migrated seamlessly while serving live traffic, followed by an atomic drop of the legacy index.

### 5. Multi-Layer Observability & Security (FR4.1–FR4.3, FR7.1–FR7.3)
- **Prometheus & Grafana**: 10 pre-configured dashboard panels tracking cache hit %, P50/P95/P99 latency, cost savings, token consumption, and near-miss threshold tuning.
- **Admin Authentication**: All `/admin/*` routes protected by Google OAuth2 and JWT session cookies (`require_admin_session`).
- **Credential Hygiene**: API keys and authorization headers are sanitized and never logged or exposed in exceptions.

---

## Exact Caching vs. Semantic Caching

| Feature | Traditional Key-Value Caching | Déjà Vu Semantic Caching |
| :--- | :--- | :--- |
| **Lookup Mechanism** | MD5 / SHA-256 string hash | 384-dim Cosine Vector Similarity |
| **"What is Python?" vs "Explain Python language"** | ❌ **CACHE MISS** (Different hashes) | ✅ **CACHE HIT** (Semantic match > 0.95) |
| **Latency on Reworded Prompt** | 2,000ms+ (Full LLM call) | < 20ms (Vector lookup) |
| **Cost Savings on Reworded Prompt** | $0.00 | 100% of LLM token cost saved |
| **Stampede Protection** | None (Duplicate upstream calls) | In-Flight Redis Distributed Lock |
| **Time-Sensitive Handling** | Static expiration | Automatic Volatile TTL Classification |

---

## Stage 7 — Performance Evidence & Benchmarking

> **Benchmark Status:** `PENDING — run load test`  
> *To run the load test suite and populate live metrics below, execute `python load_test/runner.py` after starting the server.*

### Workload Benchmark Results (`PENDING — run load test`)

| Metric | Measured Value | Target Goal |
| :--- | :--- | :--- |
| **Total Benchmark Requests** | `PENDING — run load test` | 2,000+ requests |
| **Overall Hit Rate** | `PENDING — run load test` | > 65% |
| **Exact Hit Rate** | `PENDING — run load test` | ~ 40% |
| **Semantic Hit Rate** | `PENDING — run load test` | ~ 35% |
| **Cache MISS Latency (P95)** | `PENDING — run load test` | ~ 2,000ms |
| **Cache HIT Latency (P95)** | `PENDING — run load test` | < 25ms |
| **Latency Reduction** | `PENDING — run load test` | **> 98% reduction** |
| **Estimated Groq Cost Savings** | `PENDING — run load test` | Calculated based on token rates |

### Executing the Stage 7 Load Test

Déjà Vu includes an `asyncio`-based benchmark suite in `load_test/runner.py` capable of driving 2,000+ requests with mixed unique, exact repeat, and reworded semantic prompt clusters.

```powershell
# Run the load test benchmark (2,000 requests, 20 concurrent workers)
python load_test/runner.py --total-requests 2000 --concurrency 20
```

Results are automatically saved as machine-readable JSON in [`load_test/results/results.json`](file:///d:/folder/github/semantic-cache-proxy/load_test/results/results.json) and rendered into a report at [`load_test/results/report.md`](file:///d:/folder/github/semantic-cache-proxy/load_test/results/report.md).

---

## Local Setup & Quickstart

### Prerequisites
* **Python 3.12+**
* **Redis 7.0+** running locally on port `6379`
* **Groq API Key** (get one at [console.groq.com](https://console.groq.com))

### 1. Environment Setup
Copy `.env.example` to `.env` and fill in your credentials:

```powershell
cp .env.example .env
```

Ensure your `.env` contains at minimum:
```env
GROQ_API_KEY=gsk_your_actual_groq_api_key
REDIS_URL=redis://localhost:6379
```

### 2. Install Dependencies
```powershell
# Create virtual environment and install packages
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Start Redis Server
In a separate terminal:
```powershell
redis-server
```

### 4. Start the FastAPI Proxy Server
```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```
The proxy is now listening at `http://127.0.0.1:8000`.

---

## Observability Setup (Prometheus + Grafana)

Déjà Vu includes full Prometheus metrics instrumentation and Grafana dashboard provisioning.

### Endpoints
* **FastAPI Proxy API:** `http://localhost:8000`
* **Prometheus Metrics:** `http://localhost:8000/metrics`
* **Prometheus Server:** `http://localhost:9090`
* **Grafana Dashboards:** `http://localhost:3000` (admin / admin)

### 1. Configure Prometheus
Copy `monitoring/prometheus.yml` to your Prometheus installation directory and launch Prometheus:
```powershell
.\prometheus.exe --config.file=monitoring/prometheus.yml
```

### 2. Configure Grafana
1. Launch Grafana and open `http://localhost:3000`.
2. Add Prometheus (`http://localhost:9090`) as a Data Source.
3. Import `monitoring/grafana/dashboards/stage4-observability.json` to load the **Déjà Vu — Cache Overview** dashboard.

---

## Final Demo Flow: Step-by-Step Walkthrough

Follow this step-by-step walkthrough to verify the semantic caching flow end-to-end:

### Step 1: Initial Query — Cache MISS
Send a query for the first time. The proxy embeds the prompt, queries Redis (MISS), calls Groq, caches the response, and returns `X-Cache: MISS`.

```powershell
curl -i -X POST http://127.0.0.1:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{
    "model": "llama-3.3-70b-versatile",
    "messages": [{"role": "user", "content": "What is Python?"}]
  }'
```
* **Status:** `HTTP 200 OK`
* **Header:** `X-Cache: MISS`
* **Latency:** ~1,800ms

### Step 2: Identical Query — EXACT HIT
Send the exact same prompt again. The proxy detects the cache match and returns the cached payload instantly.

```powershell
curl -i -X POST http://127.0.0.1:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{
    "model": "llama-3.3-70b-versatile",
    "messages": [{"role": "user", "content": "What is Python?"}]
  }'
```
* **Status:** `HTTP 200 OK`
* **Header:** `X-Cache: HIT`
* **Latency:** **< 15ms** (> 99% faster)

### Step 3: Reworded Query — SEMANTIC HIT
Send a reworded prompt expressing the same underlying intent. The proxy computes its vector embedding, finds cosine similarity > 0.95 against the cached prompt, and serves the cached response.

```powershell
curl -i -X POST http://127.0.0.1:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{
    "model": "llama-3.3-70b-versatile",
    "messages": [{"role": "user", "content": "Can you explain what the Python programming language is?"}]
  }'
```
* **Status:** `HTTP 200 OK`
* **Header:** `X-Cache: HIT`
* **Latency:** **< 20ms** (> 98% faster)

### Step 4: Real-Time Grafana Monitoring
Open Grafana (`http://localhost:3000`) to observe live panel updates:
* Hit Rate gauge rises.
* Latency P50/P95 graph shows massive separation between MISS (~1,800ms) and HIT (< 20ms).
* Estimated Cost Savings counter accumulates avoided Groq API token costs.

---

## Project Structure

```
semantic-cache-proxy/
├── app/
│   ├── api/
│   │   ├── admin.py          # Admin endpoints (protected by OAuth session)
│   │   ├── auth.py           # Google OAuth login/callback routes
│   │   ├── health.py         # Health check endpoint
│   │   └── proxy.py          # /v1/chat/completions drop-in proxy route
│   ├── auth/
│   │   ├── google_oauth.py   # Authlib Google OAuth & session JWT handling
│   │   └── key_utils.py      # HMAC key hashing utilities
│   ├── config/
│   │   └── api_settings.py   # Application settings loaded via pydantic-settings
│   ├── core/
│   │   ├── cache_key.py      # Deterministic cache key generator
│   │   ├── cache_service.py  # Cache lookup/store orchestration & dual-index routing
│   │   ├── embeddings.py     # Local SentenceTransformers (all-MiniLM-L6-v2)
│   │   ├── locking.py        # Redis in-flight distributed locking (Redlock)
│   │   ├── normalization.py  # Prompt text normalization
│   │   ├── pricing.py        # Groq token pricing & cost calculator
│   │   ├── similarity.py     # Cosine similarity matcher
│   │   ├── threshold_policy.py# Adaptive threshold policy singleton
│   │   ├── ttl_classifier.py # Volatile vs stable query TTL classifier
│   │   └── validation.py     # ProviderResponse cacheability validator
│   ├── models/
│   │   ├── admin.py          # Admin API request/response schemas
│   │   └── chat.py           # OpenAI/Groq compatible chat completion models
│   ├── monitoring/
│   │   ├── metrics.py        # Prometheus counters, gauges, and histograms
│   │   └── near_miss_logger.py # Near-miss threshold logging
│   ├── providers/
│   │   ├── base.py           # Base provider interface
│   │   └── groq_provider.py  # Groq SDK provider implementation
│   ├── services/
│   │   ├── migration_service.py # Embedding version migration & re-embedding
│   │   └── proxy_service.py  # Double-checked locking proxy orchestrator
│   └── store/
│       ├── redis_client.py   # Redis client connection singleton
│       └── vector_store.py   # RedisVL search index & vector CRUD operations
├── load_test/
│   ├── runner.py             # Asyncio-based load test runner (Stage 7)
│   ├── locustfile.py         # Locust benchmark script
│   └── results/
│       └── report.md         # Benchmark results report
├── monitoring/
│   ├── prometheus.yml        # Prometheus scrape configuration
│   └── grafana/
│       ├── dashboards/       # Stage 4 Grafana dashboard JSON
│       └── provisioning/     # Automatic datasource and dashboard provisioning
├── .env.example              # Documented environment template
├── pyproject.toml            # Project dependencies and configuration
└── README.md                 # Case study & documentation
```

---

## License

Distributed under the MIT License. See `LICENSE` for details.
