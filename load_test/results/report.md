# Stage 7 â€” Load Test Benchmark Report

**Executed:** 2026-08-16 16:44:58  
**Target Endpoint:** `http://localhost:8000/v1/chat/completions`  
**Model:** `llama-3.3-70b-versatile`  
**Concurrency:** `4` workers  
**Total Duration:** 214.41 seconds (0.05 req/s)  

---

## 1. Summary Metrics

| Metric | Count / Value | Percentage |
| :--- | :--- | :--- |
| **Total Requests** | 10 | 100.0% |
| **Cache Misses** | 2 | 25.00% |
| **Exact Cache Hits** | 6 | 75.0% |
| **Semantic Cache Hits** | 0 | 0.0% |
| **Total Cache Hits** | **6** | **75.0%** |
| **Error Requests** | 2 | 20.00% |
| **Total Retries** | 13 | - |

---

## 2. Latency Breakdown (milliseconds)

| Outcome Category | P50 (ms) | P95 (ms) | P99 (ms) | Min (ms) | Max (ms) | Avg (ms) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Cache MISS** (Provider Call) | 95841.2 | 176914.41 | 184120.92 | 5759.85 | 185922.54 | 95841.2 |
| **Exact HIT** | 1612.19 | 1840.35 | 1891.1 | 711.18 | 1903.79 | 1379.31 |
| **Semantic HIT** | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| **Overall Workload** | **1635.46** | **122865.6** | **173311.16** | **711.18** | **185922.54** | **24994.78** |

---

## 3. Estimated Groq Financial Savings

*Note: Cost savings are estimated based on Groq token pricing ($0.59 / 1M input tokens, $0.79 / 1M output tokens).*

- **Cost Without Caching:** $0.001136 USD
- **Actual Upstream Cost:** $0.000284 USD
- **Estimated Savings (USD):** **$0.000852 USD**
- **Cost Reduction Percentage:** **75.0%**

---

## 4. Cache Hit-Rate Convergence Curve

The hit rate converges as repeated and semantically equivalent queries populate the vector cache:

| Request Step | Cumulative Hits | Cumulative Misses | Hit Rate (%) |
| :--- | :--- | :--- | :--- |
| 10 | 6 | 2 | 75.0% |

---

## 5. Diagnostic Log for Failed Requests (ERROR)

| Request # | Status | Retries | Exception | URL | Response Body / Error |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 5 | 500 | 5 | ReadError:  | `http://localhost:8000/v1/chat/completions` | `` |
| 9 | 500 | 5 | ConnectError: All connection attempts failed | `http://localhost:8000/v1/chat/completions` | `` |

---
*Report generated automatically by `load_test/runner.py`.*
