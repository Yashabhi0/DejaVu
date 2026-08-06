# Roadmap & Tech Stack (Groq Edition)
## Semantic Caching Layer for LLM APIs

**Based on:** PRD v3.0 (Groq as sole LLM provider)
**Build order:** Backend-first (unchanged rationale — see below)

---

## 0. Build Order Decision: Backend First

Same reasoning as before, unaffected by the provider change:

1. The core product is the proxy/caching engine — the frontend is a thin demo client.
2. Nothing in the frontend can be tested until `/v1/chat/completions` exists and correctly talks to Groq.
3. Grafana/Prometheus (not custom frontend work) is your primary proof-of-value interface.
4. You can validate hit/miss logic, TTL, locking, and streaming via `curl`/Postman against Groq before writing any UI.

---

## 1. Full Tech Stack (Detailed)

| Layer | Tool / Library | Purpose | Why This Choice |
|---|---|---|---|
| **Backend language** | Python 3.11+ | Core proxy service | Strong ecosystem support for both Groq's SDK and vector DB clients |
| **Backend framework** | FastAPI | HTTP API layer, request routing | Async-native (needed for streaming), auto OpenAPI docs |
| **ASGI server** | Uvicorn | Runs the FastAPI app | Standard pairing with FastAPI, async streaming support |
| **LLM provider** | **Groq API** (`groq` Python SDK) | Chat completions on cache miss | Extremely fast inference (LPU hardware), OpenAI-compatible request/response shape, generous free tier — good fit for a portfolio project |
| **Groq models used** | e.g. `llama-3.3-70b-versatile`, `llama-3.1-8b-instant` | Actual completion generation | Swappable via `model` field in request — no code change needed to switch models |
| **Embeddings** | OpenAI `text-embedding-3-small` | Converts prompts to vectors for similarity search | Groq has no embedding model — this stays a separate, cheap, small API call |
| **Vector store** | Redis + RedisVL (or Qdrant) | Stores embeddings + responses, runs similarity search | Sub-millisecond nearest-neighbor lookups; also used for in-flight locking (FR3.5) |
| **Concurrency locking** | Redis `SETNX` / distributed lock pattern | Prevents duplicate Groq calls on simultaneous identical requests | Reuses existing Redis infra |
| **Metrics** | Prometheus (`prometheus-client`) | Collects hit rate, latency, cost-savings metrics | Standard, pairs natively with Grafana |
| **Dashboards** | Grafana | Visualizes cache performance in real time | No custom frontend needed for monitoring |
| **Admin auth** | Google OAuth 2.0 (`authlib`) | Protects dashboard/admin endpoints | Quick to integrate, fully separate from Groq key passthrough |
| **Containerization** | Docker + docker-compose | Orchestrates proxy, Redis, Prometheus, Grafana | One-command spin-up; **no Ollama container needed now** (removed since Groq is sole provider) |
| **Load testing** | Locust or custom asyncio script | Simulates 2,000+ mixed requests against Groq | Ready-made percentile latency reporting |
| **Frontend (demo site)** | React (Vite) + Tailwind | Minimal chat client to demo the proxy | Lightweight, fast to build |
| **Frontend HTTP client** | `fetch`/`axios` with manual/EventSource streaming | Talks to your proxy exactly like a Groq client would | Proves the "drop-in" claim end-to-end |
| **Version control / CI** | GitHub + GitHub Actions (optional) | Source control, optional test automation | Standard, portfolio-visible |

**Removed from previous stack:** Anthropic SDK, Ollama — no longer needed since the project now targets Groq exclusively. `providers/base.py` interface is still kept in the code structure so a second provider could be reintroduced later without a rewrite, but only `providers/groq_provider.py` ships in v1.

---

## 2. Roadmap (Backend-First Sequencing)

### Stage 1 — Core Backend Engine
- FastAPI skeleton + Docker Compose with Redis/RedisVL
- Prompt normalization (FR1.1)
- Embedding generation via OpenAI + storage (FR1.2)
- Top-5 nearest-neighbor lookup + threshold hit/miss logic (FR1.3–1.4)
- Cache key composition including Groq model name (FR1.6)
- **Checkpoint:** verify hits/misses via curl with hardcoded test prompts

### Stage 2 — Drop-In Proxy Contract for Groq
- Build `/v1/chat/completions` matching Groq's request/response shape (FR2.1)
- Add cache hit/miss response header (FR2.2)
- Integrate `groq` Python SDK for forwarding on miss (FR2.3)
- Implement streaming + server-side buffering, disconnect handling, validation before caching (FR2.4)
- **Checkpoint:** point a script using the real `groq` SDK (with your base_url swapped in) at your proxy — confirm identical behavior to calling Groq directly

### Stage 3 — Cache Policy Layer
- TTL rule-based classifier (FR3.1)
- Invalidation endpoints (FR3.2)
- Threshold-tuning endpoint (FR3.3)
- Stage-1 rule-based adaptive thresholds (FR3.4)
- In-flight request locking with Redis (FR3.5)
- **Checkpoint:** fire duplicate concurrent requests in a test script, confirm only one Groq call happens

### Stage 4 — Observability
- Prometheus metrics: hit rate, latency, cost savings (using Groq's published token pricing), cache size (FR4.1)
- Grafana dashboard panels (FR4.2)
- Near-miss analyzer/logging (FR4.3)
- **Checkpoint:** dashboard updates live as you send test traffic against Groq

### Stage 5 — Embedding Version Migration
- Versioned indexes for the OpenAI embedding model (FR6.1)
- Dual-index lookup during transition window (FR6.2, FR6.4)
- Re-embedding job for high-value old entries (FR6.3)
- Atomic old-index drop (FR6.5)
- **Checkpoint:** simulate an embedding model upgrade end-to-end on test data

### Stage 6 — Auth Layer
- Confirm Groq API key passthrough is untouched and never logged in plaintext (FR7.1, FR7.2)
- Add Google OAuth to admin endpoints and Grafana access (FR7.3)
- **Checkpoint:** unauthenticated requests to admin routes rejected; proxy calls still work with no login required

### Stage 7 — Load Testing
- Locust/asyncio script: 2,000+ mixed unique/repeated requests against Groq (FR5.2)
- Capture hit-rate convergence, latency percentiles, cost savings using Groq's pricing
- **Checkpoint:** real numbers for the README headline

### Stage 8 — Frontend Demo Website
- Scaffold React (Vite) chat UI
- Wire it to call your proxy's `/v1/chat/completions`, streaming responses to the UI
- No business logic here — dumb client, same as any real app would be
- **Checkpoint:** send a query, see Groq latency; repeat it, see instant response; reword it, still instant

### Stage 9 — Polish & Portfolio Packaging
- Record demo video: miss → hit → semantic hit → live Grafana dashboard (FR8.2)
- Write README as an internal business proposal with load test evidence
- Push clean repo with docker-compose one-liner setup

---

## 3. Summary Sequencing Table

| Stage | Focus | Frontend Involved? |
|---|---|---|
| 1 | Core caching engine | No |
| 2 | Groq-compatible proxy contract | No |
| 3 | TTL, invalidation, locking | No |
| 4 | Monitoring (Grafana/Prometheus) | No |
| 5 | Embedding migration | No |
| 6 | Auth | No |
| 7 | Load testing against Groq | No |
| 8 | Demo website | **Yes — first and only frontend stage** |
| 9 | Polish/recording | Uses frontend from Stage 8 |
