# Semantic Caching Layer for LLM APIs (Groq Edition)

A drop-in caching proxy for the Groq API. Detects semantically similar prompts
and serves cached responses instantly, cutting latency and cost on repeat queries.

## Quick start
```powershell
# 1. Set up environment
cp .env.example .env   # fill in GROQ_API_KEY

# 2. Start Redis server locally
redis-server

# 3. In a new terminal, start the FastAPI development server
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

For observability with Prometheus and Grafana, see the **Stage 4: Observability** section below.

See PRD and Roadmap docs for full requirements and build sequencing.

## Load Testing

### Prerequisites

1. The service stack (Redis + FastAPI proxy) must be running before you start the load test:
   ```powershell
   redis-server
   python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
   This exposes the proxy at `http://127.0.0.1:8000`.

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

## Frontend Demo Client

A minimal Vite + React + TypeScript + Tailwind chat UI that talks directly to
`POST /v1/chat/completions` and shows a **⚡ Cache Hit** or **🔄 Cache Miss**
badge on every assistant response, sourced from the `X-Cache` response header.

### Prerequisites

1. The backend must be running (the frontend is a pure client — it has no server
   of its own):
   ```powershell
   redis-server
   python -m uvicorn app.main:app --reload --port 8000
   ```

2. Node.js 18+ and npm must be installed locally.

### Running the dev client

```bash
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173** in your browser.

The Vite dev server proxies all `/v1/*` requests to `http://localhost:8000`, so
no CORS configuration is needed in day-to-day development. CORS is only active
when the frontend is served from a separate origin (e.g. a deployed static host).

### How the cache badge works

The demo reads the `X-Cache: HIT | MISS` header from the streaming response and
attaches a coloured badge to each assistant bubble. It contains **zero caching
logic** — it does not predict, compute, or influence cache behaviour. It is a
read-only observer of what the proxy already decided.

### Building for production

```bash
cd frontend
npm run build      # outputs to frontend/dist/
npm run preview    # serve the build locally to verify
```

Set `FRONTEND_ORIGIN` in `.env` to the deployed frontend URL so the backend's
CORS policy allows it:

```
FRONTEND_ORIGIN=https://your-deployed-frontend.example.com
```

### Project layout

```
frontend/
├── index.html
├── package.json
├── vite.config.ts          # dev proxy: /v1 → localhost:8000
├── tailwind.config.js
├── tsconfig.json
└── src/
    ├── main.tsx            # React root
    ├── index.css           # Tailwind directives
    ├── App.tsx             # state owner, send flow
    └── components/
        └── ChatWindow.tsx  # message list, input bar, HIT/MISS badge
    └── api/
        └── client.ts       # sendChatMessage(), SSE reader, X-Cache extraction
```

---

## Stage 4: Observability (Prometheus + Grafana)

Monitor cache performance, LLM costs, and near-miss threshold tuning in real-time
with Prometheus and Grafana dashboards.

### Architecture

- **FastAPI** `/metrics` endpoint exposes Prometheus-format metrics
- **Prometheus** scrapes the `/metrics` endpoint and stores time-series data
- **Grafana** visualises metrics with dashboards
- **Local installation** — Prometheus and Grafana run on your Windows machine

### Setup for Windows (Local Installation)

1. **Start the FastAPI proxy and Redis:**

   ```powershell
   # Terminal 1: Start Redis
   redis-server

   # Terminal 2: Start FastAPI proxy
   python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
   ```

2. **Install Prometheus (Windows):**

   - Download from https://prometheus.io/download/ (Windows AMD64 or ARM64)
   - Extract to `C:\Prometheus` (or your preferred location)
   - Copy `monitoring/prometheus.yml` to `C:\Prometheus\prometheus.yml`
   - Start Prometheus:
   
   ```powershell
   cd C:\Prometheus
   .\prometheus.exe
   ```
   
   Prometheus will run on **http://localhost:9090**

3. **Install Grafana (Windows):**

   - Download from https://grafana.com/grafana/download (Windows installer)
   - Run the installer and follow the wizard
   - Start Grafana service (runs automatically on Windows)
   - Access at **http://localhost:3000** (admin / admin)

4. **Configure Prometheus datasource in Grafana:**

   - Open http://localhost:3000 → **Configuration** → **Data Sources**
   - Click **Add data source** → Select **Prometheus**
   - Set URL: `http://localhost:9090`
   - Click **Save & test**

5. **Import the dashboard:**

   - Open http://localhost:3000 → **+** → **Import**
   - Upload `monitoring/grafana/dashboards/stage4-observability.json`
   - Select Prometheus datasource
   - Click **Import**

6. **Verify services are running:**

   ```powershell
   # FastAPI proxy
   curl http://127.0.0.1:8000/health
   
   # Prometheus
   curl http://127.0.0.1:9090/-/healthy
   
   # Grafana
   curl http://127.0.0.1:3000/api/health
   ```

### Endpoints

| Service | URL | Purpose |
|---------|-----|---------|
| FastAPI Proxy | `http://localhost:8000` | Chat completions API |
| Prometheus | `http://localhost:9090` | Metrics storage & queries |
| Prometheus metrics | `http://localhost:8000/metrics` | Raw Prometheus text format |
| Grafana | `http://localhost:3000` | Dashboards & visualization |
| Redis | `localhost:6379` | Cache backend |

### Prometheus Metrics (FR4.1)

All metrics are prefixed with `dejavu_`:

**Cache counters:**
- `dejavu_cache_hits_total` — Total requests served from cache
- `dejavu_cache_misses_total` — Total requests hitting the provider
- `dejavu_cache_size_entries` — Current number of cached entries (gauge)

**LLM usage:**
- `dejavu_llm_requests_total` — Total requests to upstream LLM (misses only)
- `dejavu_llm_input_tokens_total` — Total input tokens sent to LLM
- `dejavu_llm_output_tokens_total` — Total output tokens received from LLM
- `dejavu_llm_cost_usd_total` — Cumulative cost of LLM calls (USD)

**Cost savings:**
- `dejavu_estimated_cost_savings_usd_total` — Cost avoided by serving from cache (USD)

**Request latency:**
- `dejavu_request_latency_seconds` — End-to-end latency histogram (labels: `outcome=hit|miss`)

**Near-miss detection (FR4.3):**
- `dejavu_near_miss_total` — Requests with similarity in [0.70, threshold)
- `dejavu_similarity_score` — Distribution of lookup similarity scores

### Grafana Dashboard Panels (FR4.2)

The **"Déjà Vu — Semantic Cache (Stage 4: Observability)"** dashboard includes 10 panels:

1. **Cache HIT/MISS Percentage (Gauge)** — Current hit % as color-coded gauge
2. **Request Rate** — HIT / MISS / NEAR_MISS requests per second
3. **Request Latency** — P50 / P95 / P99 for HITs and MISSes separately
4. **Cache Size** — Number of entries currently stored
5. **LLM Requests Avoided** — Cumulative cache hits (avoided upstream calls)
6. **LLM Cost vs Savings** — Actual cost (MISS) vs estimated savings (HIT)
7. **Token Usage** — Input and output tokens sent to upstream LLM
8. **Near-Misses Over Time** — Queries close to but below threshold
9. **Upstream LLM Requests** — Total actual calls to Groq API
10. **Similarity Score Distribution** — Histogram of lookup scores for threshold tuning

### Testing Observability Locally

#### 1. Send test traffic (PowerShell)

```powershell
$model = "llama-3.3-70b-versatile"
$prompts = @(
    "What is Python?",
    "How do I use Python?",
    "What is JavaScript?",
    "What is Python?",  # Repeat for cache hit
)

foreach ($prompt in $prompts) {
    $body = @{
        model = $model
        messages = @(
            @{ role = "user"; content = $prompt }
        )
    } | ConvertTo-Json -Depth 3
    
    $response = Invoke-WebRequest `
        -Uri "http://127.0.0.1:8000/v1/chat/completions" `
        -Method POST `
        -ContentType "application/json" `
        -Body $body `
        -UseBasicParsing
    
    Write-Host "Status: $($response.StatusCode) | Cache: $($response.Headers['X-Cache'])"
    Start-Sleep -Milliseconds 500
}
```

#### 2. View Prometheus metrics (PowerShell)

```powershell
# Get raw metrics
$metrics = Invoke-WebRequest -Uri "http://127.0.0.1:8000/metrics" -UseBasicParsing
$metrics.Content | Select-String "dejavu_" | Select-Object -First 20
```

#### 3. Query Prometheus API (PowerShell)

```powershell
# Get current hit rate (last 5 minutes)
$query = 'rate(dejavu_cache_hits_total[5m]) / (rate(dejavu_cache_hits_total[5m]) + rate(dejavu_cache_misses_total[5m]))'
$url = "http://127.0.0.1:9090/api/v1/query?query=$([System.Uri]::EscapeDataString($query))"
$result = Invoke-WebRequest -Uri $url -UseBasicParsing | ConvertFrom-Json
$result.data.result
```

### Cost Calculation

**Groq pricing** (as of 2026-08):
- Input tokens: **$0.59 per 1M**
- Output tokens: **$0.79 per 1M**
- Model: `llama-3.3-70b-versatile`

Formula for a single request:
```
Cost (USD) = (input_tokens / 1,000,000) × 0.59 + (output_tokens / 1,000,000) × 0.79
```

Example: 100 input + 50 output tokens = (100/1M)×0.59 + (50/1M)×0.79 ≈ **$0.0000790**

Cache hit savings are calculated as the cost of avoided LLM calls.

### Near-Miss Tuning (FR4.3)

"Near-misses" are requests whose best similarity score falls in the range **[0.70, threshold)**,
indicating the cache almost served a response but the threshold was too strict.

Use the **"Threshold vs Hit Rate"** and **"Near-Misses Over Time"** panels to:
1. Monitor near-miss rate over time
2. Lower the threshold gradually if near-miss rate is high
3. Verify hit rate improves without false positives

**Sensitive data protection:** Near-miss logs never include prompts, responses, API keys,
or personal data — only similarity scores and threshold values.

### Troubleshooting Stage 4

**Prometheus not scraping metrics:**
- Check `monitoring/prometheus.yml` target: should be `127.0.0.1:8000`
- Verify FastAPI is running: `curl http://localhost:8000/health`
- Check Prometheus UI: **http://localhost:9090 → Status → Targets**
- Verify Prometheus is using the correct config file: restart with `--config.file=C:\path\to\prometheus.yml`

**Grafana dashboard not loading:**
- Verify Prometheus datasource is configured: **http://localhost:3000 → Configuration → Data Sources**
- Test datasource connection: click "Test" button in data source configuration
- Ensure dashboard JSON file exists: `monitoring/grafana/dashboards/stage4-observability.json`
- Restart Grafana: Services → Grafana → Restart (or stop/start from Services panel)

**No metrics appearing:**
- Send a request to the proxy: 
  ```powershell
  $body = @{model="llama-3.3-70b-versatile";messages=@(@{role="user";content="Hello"})} | ConvertTo-Json -Depth 3
  curl -X POST http://localhost:8000/v1/chat/completions -H "Content-Type: application/json" -d $body
  ```
- Wait ~5 seconds for Prometheus scrape interval
- Check `/metrics` endpoint: `curl http://localhost:8000/metrics | Select-String "dejavu_" | Select-Object -First 10`

**Prometheus running but not scraping:**
- Verify Windows Firewall isn't blocking localhost:8000
- Check Prometheus logs for errors (usually in `C:\Prometheus\` directory or stdout)
- Ensure proxy is actually serving requests and metrics (check proxy logs)
