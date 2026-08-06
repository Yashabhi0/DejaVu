# Product Requirements Document
## Semantic Caching Layer for LLM APIs (Groq Edition)

**Version:** 3.0 (Groq as sole LLM provider)
**Status:** Ready for Build
**Owner:** [Your Name]
**Last Updated:** 2026-08-05

---

## 1. Overview

A middleware caching service that sits between client applications and the **Groq API**. It detects semantically similar prompts that have already been answered and serves the cached response instead of forwarding the request to Groq — cutting latency to near-zero on hits and reducing API spend on typical workloads.

The service exposes a **Groq-API-compatible proxy** (Groq's chat completions endpoint uses an OpenAI-compatible request/response contract). Any self-built application — website, CLI tool, chatbot — adopts it by changing only its base URL.

A demo website (self-built chat client) will be built alongside the proxy to visually demonstrate cache miss → hit → semantic hit → live dashboard.

> **Note on provider scope:** This version narrows the original multi-provider design (OpenAI/Anthropic/Ollama) down to **Groq only** for LLM chat completions. Provider-routing logic (FR2.3 in prior versions) is simplified accordingly — no `model`-based multi-provider branching is needed for v1, though the provider interface is still kept abstracted in code so a second provider could be added later without a rewrite.

> **Note on embeddings:** Groq is an inference provider for open-weight chat/completion models (Llama, Mixtral, Gemma, etc.) — it does **not** offer a text embedding model. Embeddings still require a separate embedding source. **Decision: continue using OpenAI's `text-embedding-3-small`** purely for embedding generation (a tiny, cheap, separate API call), while all actual chat completions go through Groq. This keeps the "smart matching" accurate without depending on Groq for something it doesn't provide.

## 2. Problem Statement

Applications calling the Groq API repeatedly send prompts that are semantically identical or near-identical to prior requests ("What is Python?" vs. "Explain Python to me"). Exact-string caching misses these duplicates entirely, so teams pay full price and full latency for answers they've already generated — even though Groq is already fast, cache hits are still faster and free. There is no drop-in layer that solves this for Groq without requiring application code changes.

## 3. Goals & Success Metrics

| Goal | Metric | Target |
|---|---|---|
| Reduce redundant Groq API spend | % reduction in cost on repeated-query workloads | 30–60% |
| Reduce latency on repeat queries | Latency, cache hit vs. miss | Hits <50ms (vs. Groq's already-fast ~100–300ms misses) |
| Prove correctness of caching | % of cache hits that are semantically wrong ("bad hits") | <2% at chosen threshold |
| Demonstrate at realistic scale | Load test volume | 2,000+ requests, mixed unique/repeated |
| Zero-friction adoption | Code changes required to integrate | Base URL swap only |
| Prevent duplicate LLM calls on simultaneous requests | Duplicate calls for same/similar prompt within lock window | 0 |

## 4. Non-Goals (Out of Scope for v1)

- Fine-tuning or training custom embedding models.
- Multi-tenant billing system (single-tenant; each client supplies its own Groq API key).
- Caching for image, audio, or embedding-generation endpoints (text chat completions only).
- Multi-provider routing (OpenAI/Anthropic/Ollama) — deferred; Groq only for v1.
- Horizontal auto-scaling / distributed deployment (single-node Docker Compose for v1).
- Integrating with closed consumer apps (ChatGPT app, Claude.ai, etc.) — not technically possible, excluded by design.

## 5. Target Users

- **Primary:** Engineering teams / solo builders running Groq-backed products (self-built websites, chatbots, CLI tools) who want to cut API cost/latency without changing application code.
- **Secondary (portfolio context):** Hiring managers/engineers evaluating this as a demonstration of infrastructure engineering ability.

## 6. System Architecture

```
Self-Built Client (Website / CLI / Chatbot)
   │  sends request to YOUR proxy base URL, with client's OWN Groq API key
   ▼
FastAPI Proxy Layer
   │
   ├─► Light-normalize prompt text
   ├─► Embed prompt (OpenAI text-embedding-3-small, tagged with model version)
   ├─► Acquire in-flight lock for this cache key
   ├─► Query Vector Store (versioned index) for top-5 nearest neighbors
   │
   ├── HIT (best of top-5 ≥ threshold) ──► Return cached response (instant, releases waiters)
   │
   └── MISS ──► Forward request + client's own Groq API key to Groq API
                 ├─► Stream response to client
                 ├─► Buffer full response server-side (continues even if client disconnects)
                 ├─► Validate: finish_reason == "stop", no error status, non-empty
                 ├─► If valid: store {embedding, response, metadata} in current-version index
                 └─► Release lock, release any waiting duplicate requests with this response

Prometheus ◄── metrics from Proxy Layer
Grafana ◄── dashboards from Prometheus (admin-facing, behind Google OAuth)
```

**Cache key composition:** `hash(system_prompt) + groq_model + temperature + max_tokens + prompt_embedding`. Identical user prompts under different system prompts, Groq models (e.g. `llama-3.3-70b-versatile` vs `mixtral-8x7b`), or generation parameters never share a cache entry. Client API keys are hashed (never stored in plaintext) and may optionally scope cache entries per client/account.

## 7. Functional Requirements

### FR1 — Cache Index & Similarity Engine
- FR1.1: Preprocessing/normalization before embedding: lowercase, trim whitespace, collapse repeated punctuation. No stemming/stopword removal. Filler-phrase stripping deferred to a later tuning pass driven by near-miss data (FR4.3).
- FR1.2: Embed every incoming prompt via OpenAI `text-embedding-3-small`; store embedding + response in the vector store, tagged with embedding model version.
- FR1.3: Query the vector store for the **top-5 nearest neighbors** (not just top-1), since approximate nearest-neighbor indexes can return the best match slightly out of order.
- FR1.4: If the highest-scoring candidate's cosine similarity ≥ configurable threshold (default 0.95) → hit, return stored response. Otherwise → miss, forward to Groq.
- FR1.5: On miss, forward to Groq, capture full response (tokens, model ID, finish reason), and store with metadata: timestamp, TTL expiry, hit count, original prompt text (retained for future re-embedding during embedding-model migration — FR6).
- FR1.6: Incorporate system prompt hash + generation parameters (temperature, max_tokens, Groq model name) into the cache key.

### FR2 — Drop-In Proxy API
- FR2.1: FastAPI service mirrors Groq's chat completions request/response contract (OpenAI-compatible), so any self-built client adopts it via base-URL swap only.
- FR2.2: Response includes an additional header indicating cache hit/miss.
- FR2.3: Single-provider routing to Groq for v1; provider logic kept behind an abstract interface (`providers/base.py`) so a second provider could be added later without touching route code.
- FR2.4: **Streaming behavior:**
  - Cache hits return instantly, no streaming.
  - Cache misses stream to the client live while simultaneously buffering the full response server-side.
  - If the client disconnects mid-stream, buffering continues server-side regardless — the completed response is still validated and cached.
  - A response is cached **only if** `finish_reason == "stop"`, no error status from Groq, and non-empty buffered content. Truncated or errored responses are never cached.

### FR3 — Cache Policies, Eviction & Concurrency
- FR3.1: **TTL** — rule-based classifier at storage time: prompts containing time-sensitive keywords (*today, latest, current, now, this week*) → short TTL (1h) or skip caching; otherwise → long TTL (24h+).
- FR3.2: Invalidation triggers: on system-prompt change, on Groq model change/deprecation, and manual invalidation via API by prefix/tag.
- FR3.3: Threshold-tuning endpoint that replays historical data at multiple similarity thresholds and reports hit rate vs. wrong-answer rate — the core portfolio talking point.
- FR3.4: **Adaptive thresholds**, two stages:
  - Stage 1 (v1): fixed threshold per request type — 0.90 for classification/constrained-answer tasks, 0.98 or cache-skip for creative/open-ended generation.
  - Stage 2 (optional, post-v1): adjust per-category thresholds based on feedback signals (thumbs up/down or detected bad hits).
- FR3.5: **Concurrency locking** — Redis-based in-flight lock per cache key on miss; duplicate simultaneous requests wait for the first to complete rather than independently calling Groq. Lock releases and resolves all waiters once the (validated) response is stored.

### FR4 — Monitoring & Analytics
- FR4.1: Prometheus metrics: hit rate (overall, per-Groq-model), latency (hit vs. miss), estimated cost savings per hour/day, cache size and eviction rate, similarity score distribution.
- FR4.2: Grafana dashboard: real-time hit rate, cumulative cost savings, latency comparison (P50/P95/P99), cache capacity utilization, 7-day threshold-vs-hit-rate time series. Behind Google OAuth (FR7).
- FR4.3: Near-miss analyzer: logs queries just below threshold, feeding future normalization/threshold tuning.

### FR5 — Deployment & Load Testing
- FR5.1: Docker Compose stack: FastAPI proxy, Redis/RedisVL, Prometheus, Grafana, with pre-configured Grafana dashboards. (No Ollama container needed now that Groq is the sole provider.)
- FR5.2: Load test: 2,000+ requests (mixed unique/repeated) against Groq, reporting hit-rate convergence, latency percentiles, and total cost savings (based on Groq's published token pricing).

### FR6 — Embedding Model Versioning & Migration
- FR6.1: Vectors stored in version-specific indexes (e.g. `cache_index_v1`), tagged with embedding model version. (Note: this concerns the OpenAI embedding model version — independent of which Groq model generated the cached answer.)
- FR6.2: On embedding model upgrade, new writes go to a new index; lookups check the new index first.
- FR6.3: High-value old entries are migrated by re-embedding their **stored original text** with the new embedding model and reusing the already-known-good cached response — no vector conversion, since that's not mathematically possible across embedding models.
- FR6.4: Transition window (48–72h) with dual-index fallback lookups.
- FR6.5: Old index dropped in a single atomic operation after the transition window.

### FR7 — Authentication & Authorization
- FR7.1: **Groq API calls:** the client's own Groq API key is passed through unchanged in the request header, exactly as if calling Groq directly. The proxy never generates, owns, or centrally stores Groq keys.
- FR7.2: The proxy never logs or persists a client's Groq API key in plaintext. If used for cache scoping, only a hash of the key is stored.
- FR7.3: **Admin/dashboard access:** protected by Google OAuth — entirely separate from, and unrelated to, the Groq key passthrough in FR7.1.

### FR8 — Demo Client Website
- FR8.1: A self-built, minimal chat website (own frontend, own backend calling the proxy) demonstrating the system end-to-end against Groq.
- FR8.2: Demo flow to record: fresh query → cache miss (visible Groq latency) → same query again → cache hit (instant) → semantically reworded query → still a cache hit → Grafana dashboard updating live.

## 8. Non-Functional Requirements

- **Latency:** Cache hits resolve in <50ms end-to-end (excluding network) — a meaningful improvement even against Groq's already-low inference latency.
- **Correctness:** False-positive hit rate measured per request category, kept under category-specific targets.
- **Reliability:** Groq outage or vector store failure fails gracefully — pass-through attempt to Groq on any cache lookup failure, never a hard error to the client.
- **Observability:** Every request emits a hit/miss metric; no silent failures.
- **Portability:** Entire stack runs via a single `docker-compose up`.
- **Security:** No Groq API key ever persisted in plaintext; admin surfaces access-controlled.

## 9. API Surface (v1)

| Endpoint | Method | Purpose |
|---|---|---|
| `/v1/chat/completions` | POST | Groq-compatible proxy endpoint (drop-in) |
| `/cache/invalidate` | POST | Manual invalidation by prefix/tag/model/system-prompt-hash (admin-only) |
| `/cache/threshold-test` | POST | Run historical data against candidate thresholds (admin-only) |
| `/cache/migrate-status` | GET | Migration progress between embedding index versions (admin-only) |
| `/metrics` | GET | Prometheus scrape endpoint |
| `/health` | GET | Liveness/readiness check |
| `/auth/google/callback` | GET | OAuth callback for admin dashboard login |

## 10. Milestones & Timeline

| Phase | Scope | Duration |
|---|---|---|
| 1 | Cache index, similarity engine, normalization, top-k lookup | Day 1–3 |
| 2 | Drop-in proxy API for Groq, streaming, disconnect/validation handling | Day 3–5 |
| 3 | TTL, invalidation, threshold tuning, adaptive thresholds, concurrency locking | Day 5–8 |
| 4 | Monitoring, dashboards, near-miss analyzer | Day 8–10 |
| 5 | Containerization & load testing against Groq | Day 10–12 |
| 6 | Embedding version migration logic, demo website, Google OAuth admin access | Day 12–15 |
| 7 | Portfolio polish (demo recording, README as business case) | Day 15–16 |

## 11. Risks

- **Approximate nearest-neighbor index drift at scale:** mitigated by top-5 candidate checking, not fully eliminated at very large scale — acceptable for v1.
- **Rule-based TTL/threshold classifiers are heuristic:** may misclassify edge cases initially; Stage 2 adaptive tuning and near-miss analysis exist to correct this over time.
- **Dependency on two providers instead of one:** Groq for completions + OpenAI for embeddings means two API keys and two points of failure. Mitigation: embedding calls are cheap and small — a self-hosted open-source embedding model (e.g. `sentence-transformers`) could later remove the OpenAI dependency entirely if desired; flagged as a v2 option, not required now.
- **Groq model deprecation:** Groq's hosted open-weight models change over time; cache invalidation-by-model (FR3.2) handles this, but model names should be tracked, not hardcoded.

## 12. Deliverables (Definition of Done)

- Working Docker Compose stack (proxy + Redis/RedisVL + Prometheus + Grafana).
- Concurrency-safe cache writes (no duplicate Groq calls under simultaneous identical requests).
- Working embedding-version migration path with atomic old-index cleanup.
- Google-OAuth-protected admin dashboard.
- Self-built demo website client, functioning as a real (if minimal) drop-in consumer of the proxy, using Groq under the hood.
- Load test report: hit-rate convergence, latency percentiles (P50/P95/P99), cost savings vs. Groq's published pricing, run against 2,000+ mixed requests.
- README written as an internal business proposal, with load-test evidence and a deployment guide.
- Recorded demo per FR8.2.
- Headline metric stated up front: cost reduction % and P95 latency reduction % from the load test.
