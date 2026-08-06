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

## Frontend Demo Client

A minimal Vite + React + TypeScript + Tailwind chat UI that talks directly to
`POST /v1/chat/completions` and shows a **⚡ Cache Hit** or **🔄 Cache Miss**
badge on every assistant response, sourced from the `X-Cache` response header.

### Prerequisites

1. The backend must be running (the frontend is a pure client — it has no server
   of its own):
   ```bash
   docker-compose up --build   # starts proxy on :8000
   ```
   Or for backend-only dev without Docker:
   ```bash
   uvicorn app.main:app --reload --port 8000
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
