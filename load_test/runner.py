"""
Asyncio-based Load Test & Benchmark System for DÃ©jÃ  Vu Semantic Cache Proxy (Stage 7).

Features:
- Sends 2,000+ requests to /v1/chat/completions with configurable concurrency.
- Workload mix: unique requests (MISS), exact repeated prompts (EXACT HIT), and reworded semantic clusters (SEMANTIC HIT).
- Robust retry logic with exponential backoff for transient HTTP 502/503/504 errors.
- Primary-source cache classification using backend headers (X-Cache) and response payload metadata (cached).
- Measures overall, exact, and semantic hit rates.
- Measures latency (p50, p95, p99, min, max, avg) per outcome category (MISS vs EXACT HIT vs SEMANTIC HIT).
- Captures cumulative hit-rate convergence over time.
- Calculates estimated Groq cost savings using configurable token pricing.
- Outputs machine-readable JSON (load_test/results/results.json) and human-readable Markdown (load_test/results/report.md).

Usage:
    python load_test/runner.py [options]

Options:
    --url TEXT             API endpoint URL [default: http://localhost:8000/v1/chat/completions]
    --total-requests INT   Total requests to execute [default: 2000]
    --concurrency INT      Concurrent worker tasks [default: 20]
    --model TEXT           Model ID to pass in request [default: llama-3.3-70b-versatile]
    --input-price FLOAT    Groq input token price per 1M tokens in USD [default: 0.59]
    --output-price FLOAT   Groq output token price per 1M tokens in USD [default: 0.79]
    --output-dir PATH      Directory to save output reports [default: load_test/results]
    --max-retries INT      Max retries for transient HTTP errors (502/503/504) [default: 5]
    --backoff-factor FLOAT Base exponential backoff factor in seconds [default: 0.5]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import random
import string
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("load_test_runner")

# â”€â”€ Semantic Workload Clusters â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# Clusters of semantically equivalent queries. Prompt [0] in each cluster is
# the canonical seed; subsequent prompts are reworded variations.

_SEMANTIC_CLUSTERS: list[list[str]] = [
    [
        "What is the capital of France?",
        "Which city is the capital of France?",
        "Can you tell me the capital city of France?",
        "What city serves as France's capital?",
    ],
    [
        "What is Python?",
        "Explain what Python programming language is.",
        "Give me a brief overview of the Python programming language.",
        "Could you describe the Python language?",
    ],
    [
        "How does garbage collection work in Java?",
        "Explain Java garbage collection mechanisms.",
        "What is the garbage collector in Java and how does it clean memory?",
        "Describe how Java handles memory garbage collection.",
    ],
    [
        "What is the difference between SQL and NoSQL databases?",
        "Compare SQL vs NoSQL database architecture.",
        "How do SQL databases differ from NoSQL databases?",
        "Explain the key differences between relational SQL and NoSQL databases.",
    ],
    [
        "What are the main benefits of using Docker containers?",
        "Why should developers use Docker for containerization?",
        "Explain the advantages of Docker containers over traditional VMs.",
        "What problem does Docker solve for application deployment?",
    ],
    [
        "Explain the concept of machine learning in simple terms.",
        "What is machine learning and how does it work?",
        "Give a beginner-friendly explanation of machine learning.",
        "How would you explain machine learning to a non-technical person?",
    ],
    [
        "How does HTTPS encryption work?",
        "Explain how SSL/TLS encryption secures HTTPS web connections.",
        "What happens during an HTTPS SSL handshake?",
        "How do certificates and encryption secure HTTPS communication?",
    ],
    [
        "What is a REST API?",
        "Describe the principles of RESTful API architecture.",
        "What makes an API RESTful?",
        "Explain how REST APIs work and their core constraints.",
    ],
    [
        "What is the difference between a process and a thread?",
        "Compare operating system processes vs threads.",
        "Explain threads versus processes in multithreaded systems.",
        "How does a process differ from a thread in OS memory execution?",
    ],
    [
        "How does Redis implement in-memory key-value caching?",
        "Explain how Redis works as an in-memory database and cache.",
        "What makes Redis so fast for caching data?",
        "Describe Redis in-memory storage and caching mechanisms.",
    ],
]

_EXACT_REPEATED_PROMPTS: list[str] = [
    "What are the SOLID principles of object-oriented design?",
    "Explain how recursion works in computer science.",
    "What is the purpose of Git version control?",
    "Describe the difference between HTTP GET and POST requests.",
    "What is horizontal scaling versus vertical scaling?",
]


def generate_unique_prompt() -> str:
    """Generate a unique prompt guaranteed to be a cache MISS."""
    token = "".join(random.choices(string.ascii_lowercase + string.digits, k=10))
    return f"Explain synthetic quantum token {token}-{uuid.uuid4().hex[:6]} domain architecture."


_SENSITIVE_HEADER_KEYS = {
    "authorization",
    "x-api-key",
    "api-key",
    "cookie",
    "set-cookie",
    "proxy-authorization",
}


def _filter_relevant_headers(headers: httpx.Headers | dict[str, str] | None) -> dict[str, str]:
    """Filter response headers to capture upstream/cache diagnostic headers without exposing credentials."""
    if not headers:
        return {}
    filtered: dict[str, str] = {}
    for k, v in headers.items():
        lk = k.lower()
        if lk not in _SENSITIVE_HEADER_KEYS:
            if any(s in lk for s in ("key", "token", "secret", "auth")):
                filtered[k] = "[REDACTED]"
            else:
                filtered[k] = v
    return filtered


# â”€â”€ Benchmark Result Data Structures â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@dataclass
class RequestRecord:
    index: int
    prompt_type: str  # "unique", "exact_repeat", "semantic_cluster"
    prompt: str
    status_code: int
    x_cache: str       # "HIT", "MISS", "NONE"
    category: str      # "MISS", "EXACT_HIT", "SEMANTIC_HIT", "ERROR"
    latency_ms: float
    timestamp: float
    retries: int = 0
    response_body: str | None = None
    relevant_headers: dict[str, str] = field(default_factory=dict)
    exception_type: str | None = None
    exception_message: str | None = None
    url: str = ""


@dataclass
class PercentileStats:
    p50: float = 0.0
    p95: float = 0.0
    p99: float = 0.0
    min: float = 0.0
    max: float = 0.0
    avg: float = 0.0


@dataclass
class CategoryStats:
    count: int = 0
    latency: PercentileStats = field(default_factory=PercentileStats)


@dataclass
class ConvergencePoint:
    request_count: int
    cumulative_hits: int
    cumulative_misses: int
    hit_rate_pct: float


# â”€â”€ Latency Math Helper â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def calculate_percentiles(latencies: list[float]) -> PercentileStats:
    if not latencies:
        return PercentileStats()

    sorted_l = sorted(latencies)
    n = len(sorted_l)

    def percentile(p: float) -> float:
        k = (n - 1) * (p / 100.0)
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return sorted_l[f]
        d0 = sorted_l[f] * (c - k)
        d1 = sorted_l[c] * (k - f)
        return d0 + d1

    return PercentileStats(
        p50=round(percentile(50), 2),
        p95=round(percentile(95), 2),
        p99=round(percentile(99), 2),
        min=round(sorted_l[0], 2),
        max=round(sorted_l[-1], 2),
        avg=round(sum(sorted_l) / n, 2),
    )


# â”€â”€ Load Test Execution Engine â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


class LoadTestRunner:
    def __init__(
        self,
        url: str,
        total_requests: int = 2000,
        concurrency: int = 20,
        model: str = "llama-3.3-70b-versatile",
        input_price_per_1m: float = 0.59,
        output_price_per_1m: float = 0.79,
        output_dir: str = "load_test/results",
        max_retries: int = 5,
        backoff_factor: float = 0.5,
    ) -> None:
        self.url = url
        self.total_requests = total_requests
        self.concurrency = concurrency
        self.model = model
        self.input_price_per_1m = input_price_per_1m
        self.output_price_per_1m = output_price_per_1m
        self.output_dir = Path(output_dir)
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor

        self.seen_prompts: set[str] = set()
        self.records: list[RequestRecord] = []
        self.convergence_curve: list[ConvergencePoint] = []

    def build_workload(self) -> list[tuple[str, str]]:
        """Generate a balanced workload mix for the benchmark:
        - Seeds active prompts/clusters first so initial responses populate the cache.
        - For small runs (e.g. total_requests <= 15), uses a deterministic sequence:
          1 seed canonical prompt (MISS), followed by alternating exact repeats and semantic variations.
        - For larger runs, preserves the intended workload composition:
          ~25% unique prompts (MISS), 40% exact repeated prompts (EXACT HIT), 35% semantically reworded prompts (SEMANTIC HIT).
        """
        workload: list[tuple[str, str]] = []

        if self.total_requests <= 15:
            # Small controlled runs: use a fresh unique semantic cluster so
            # the first request is guaranteed to exercise the MISS -> Groq path.
            test_id = uuid.uuid4().hex[:10]

            canonical_seed = (
                f"Explain the architecture of the DejaVu load-test system "
                f"for isolated benchmark {test_id}."
            )

            variations = [
                f"Describe how the DejaVu benchmark system works for test {test_id}.",
                f"Can you explain the architecture used by DejaVu in benchmark {test_id}?",
                f"Give an overview of the DejaVu load-test architecture for {test_id}.",
            ]

            workload.append(("semantic_cluster", canonical_seed))

            remaining = self.total_requests - 1

            for i in range(remaining):
                if i % 2 == 0:
                    workload.append(("exact_repeat", canonical_seed))
                else:
                    var_prompt = variations[(i // 2) % len(variations)]
                    workload.append(("semantic_cluster", var_prompt))

            return workload[: self.total_requests]
        # Standard workload generation for larger benchmark runs
        num_cluster_seeds = max(1, min(len(_SEMANTIC_CLUSTERS), self.total_requests // 10))
        num_exact_seeds = max(0, min(len(_EXACT_REPEATED_PROMPTS), self.total_requests // 20))

        active_clusters = _SEMANTIC_CLUSTERS[:num_cluster_seeds]
        active_exact_prompts = _EXACT_REPEATED_PROMPTS[:num_exact_seeds]

        # All exact prompt strings that are seeded
        seeded_exact_prompts = [c[0] for c in active_clusters] + active_exact_prompts

        # 1. Warmup / Seed Phase: add seed prompts to populate cache first
        for cluster in active_clusters:
            workload.append(("semantic_cluster", cluster[0]))
        for prompt in active_exact_prompts:
            workload.append(("exact_repeat", prompt))

        # 2. Main Workload Phase: fill remaining requests using seeded entries
        remaining = self.total_requests - len(workload)
        for _ in range(max(0, remaining)):
            roll = random.random()
            if roll < 0.25:
                workload.append(("unique", generate_unique_prompt()))
            elif roll < 0.65:
                prompt = random.choice(seeded_exact_prompts)
                workload.append(("exact_repeat", prompt))
            else:
                cluster = random.choice(active_clusters)
                variations = cluster[1:] if len(cluster) > 1 else cluster
                prompt = random.choice(variations)
                workload.append(("semantic_cluster", prompt))

        return workload[: self.total_requests]

    async def _send_request(
        self,
        client: httpx.AsyncClient,
        sem: asyncio.Semaphore,
        index: int,
        prompt_type: str,
        prompt: str,
    ) -> RequestRecord:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.7,
            "max_tokens": 256,
        }

        retries_done = 0
        status_code = 500
        x_cache = "NONE"
        latency_ms = 0.0
        response_data: dict[str, Any] | None = None
        response_body: str | None = None
        relevant_headers: dict[str, str] = {}
        exception_type: str | None = None
        exception_message: str | None = None

        async with sem:
            t0 = time.perf_counter()
            for attempt in range(self.max_retries + 1):
                exception_type = None
                exception_message = None
                response_body = None
                relevant_headers = {}

                try:
                    resp = await client.post(self.url, json=payload, headers=headers, timeout=120.0)
                    status_code = resp.status_code
                    x_cache = resp.headers.get("x-cache", "").upper() or "NONE"
                    relevant_headers = _filter_relevant_headers(resp.headers)

                    try:
                        response_body = resp.text
                    except Exception:
                        response_body = "<unable to decode response text>"

                    try:
                        response_data = resp.json()
                    except Exception:
                        response_data = None

                    # Check for transient upstream HTTP errors (502 Bad Gateway, 503 Service Unavailable, 504 Gateway Timeout)
                    if status_code in (502, 503, 504) and attempt < self.max_retries:
                        retries_done += 1
                        backoff = self.backoff_factor * (2 ** attempt) + random.uniform(0, 0.1)
                        logger.warning(
                            "Request #%d got HTTP %d on attempt %d/%d. Retrying in %.2fs...",
                            index, status_code, attempt + 1, self.max_retries + 1, backoff,
                        )
                        await asyncio.sleep(backoff)
                        continue

                    # Non-transient or successful response (or max retries reached)
                    break
                except (httpx.TransportError, httpx.TimeoutException, asyncio.TimeoutError, Exception) as exc:
                    exception_type = type(exc).__name__
                    exception_message = str(exc)
                    if attempt < self.max_retries:
                        retries_done += 1
                        backoff = self.backoff_factor * (2 ** attempt) + random.uniform(0, 0.1)
                        logger.warning(
                            "Request #%d network/timeout error (%s: %s) on attempt %d/%d. Retrying in %.2fs...",
                            index, exception_type, exception_message, attempt + 1, self.max_retries + 1, backoff,
                        )
                        await asyncio.sleep(backoff)
                        continue
                    else:
                        logger.error("Request #%d failed after %d retries: %s: %s", index, retries_done, exception_type, exception_message)
                        status_code = 500
                        x_cache = "NONE"
                        break

            latency_ms = (time.perf_counter() - t0) * 1000.0

        # Primary source cache classification using response header and response body
        is_hit = (x_cache == "HIT") or (isinstance(response_data, dict) and response_data.get("cached") is True)
        is_miss = (x_cache == "MISS") or (isinstance(response_data, dict) and response_data.get("cached") is False)

        if not (200 <= status_code < 300):
            # Failed requests must never be classified as cache misses
            category = "ERROR"
            logger.error(
                "Request #%d final ERROR [status=%d retries=%d url=%s]: exception=%s: %s headers=%s body=%s",
                index,
                status_code,
                retries_done,
                self.url,
                exception_type or "None",
                exception_message or "None",
                json.dumps(relevant_headers),
                (response_body[:300] + "...") if response_body and len(response_body) > 300 else (response_body or "None"),
            )
        elif is_hit:
            # Backend confirmed cache HIT
            if prompt_type == "exact_repeat" or prompt in self.seen_prompts:
                category = "EXACT_HIT"
            elif prompt_type == "semantic_cluster":
                category = "SEMANTIC_HIT"
            else:
                category = "EXACT_HIT" if prompt in self.seen_prompts else "SEMANTIC_HIT"
        elif is_miss:
            category = "MISS"
        else:
            category = "MISS"

        self.seen_prompts.add(prompt)

        return RequestRecord(
            index=index,
            prompt_type=prompt_type,
            prompt=prompt,
            status_code=status_code,
            x_cache=x_cache,
            category=category,
            latency_ms=latency_ms,
            timestamp=time.time(),
            retries=retries_done,
            response_body=response_body if category == "ERROR" else None,
            relevant_headers=relevant_headers if category == "ERROR" else {},
            exception_type=exception_type if category == "ERROR" else None,
            exception_message=exception_message if category == "ERROR" else None,
            url=self.url,
        )

    async def run(self) -> dict[str, Any]:
        logger.info(
            "Starting Stage 7 Load Test: total_requests=%d, concurrency=%d, url=%s, max_retries=%d",
            self.total_requests,
            self.concurrency,
            self.url,
            self.max_retries,
        )

        workload = self.build_workload()
        sem = asyncio.Semaphore(self.concurrency)
        limits = httpx.Limits(max_keepalive_connections=self.concurrency, max_connections=self.concurrency * 2)

        start_time = time.time()

        async with httpx.AsyncClient(limits=limits, timeout=120.0) as client:
            tasks = [
                self._send_request(client, sem, idx + 1, p_type, prompt)
                for idx, (p_type, prompt) in enumerate(workload)
            ]

            # Execute tasks and collect results
            self.records = []
            hits_so_far = 0
            misses_so_far = 0

            for future in asyncio.as_completed(tasks):
                record = await future
                self.records.append(record)

                if record.category in ("EXACT_HIT", "SEMANTIC_HIT"):
                    hits_so_far += 1
                elif record.category == "MISS":
                    misses_so_far += 1

                count_so_far = len(self.records)
                if count_so_far % 50 == 0 or count_so_far == self.total_requests:
                    total_valid = hits_so_far + misses_so_far
                    rate = (hits_so_far / total_valid * 100.0) if total_valid > 0 else 0.0
                    self.convergence_curve.append(
                        ConvergencePoint(
                            request_count=count_so_far,
                            cumulative_hits=hits_so_far,
                            cumulative_misses=misses_so_far,
                            hit_rate_pct=round(rate, 2),
                        )
                    )

        total_duration = time.time() - start_time
        logger.info("Load Test Run Completed in %.2f seconds", total_duration)

        return self.analyze_results(total_duration)

    def analyze_results(self, duration_sec: float) -> dict[str, Any]:
        total_reqs = len(self.records)
        successful_reqs = [r for r in self.records if 200 <= r.status_code < 300]
        misses = [r for r in self.records if r.category == "MISS"]
        exact_hits = [r for r in self.records if r.category == "EXACT_HIT"]
        semantic_hits = [r for r in self.records if r.category == "SEMANTIC_HIT"]
        errors = [r for r in self.records if r.category == "ERROR"]
        total_retries = sum(r.retries for r in self.records)

        total_hits = len(exact_hits) + len(semantic_hits)
        valid_total = total_hits + len(misses)

        overall_hit_rate = (total_hits / valid_total * 100.0) if valid_total > 0 else 0.0
        exact_hit_rate = (len(exact_hits) / valid_total * 100.0) if valid_total > 0 else 0.0
        semantic_hit_rate = (len(semantic_hits) / valid_total * 100.0) if valid_total > 0 else 0.0

        all_latencies = [r.latency_ms for r in successful_reqs]
        miss_latencies = [r.latency_ms for r in misses]
        exact_latencies = [r.latency_ms for r in exact_hits]
        semantic_latencies = [r.latency_ms for r in semantic_hits]

        overall_percentiles = calculate_percentiles(all_latencies)
        miss_percentiles = calculate_percentiles(miss_latencies)
        exact_percentiles = calculate_percentiles(exact_latencies)
        semantic_percentiles = calculate_percentiles(semantic_latencies)

        # Cost savings estimation:
        # Assuming average query ~80 tokens input, ~120 tokens output per request
        avg_input_tokens = 80
        avg_output_tokens = 120

        cost_per_req_usd = (
            (avg_input_tokens / 1_000_000.0) * self.input_price_per_1m
            + (avg_output_tokens / 1_000_000.0) * self.output_price_per_1m
        )

        estimated_llm_calls_avoided = total_hits
        estimated_cost_savings_usd = round(estimated_llm_calls_avoided * cost_per_req_usd, 6)
        estimated_total_cost_without_cache_usd = round(valid_total * cost_per_req_usd, 6)
        estimated_actual_cost_usd = round(len(misses) * cost_per_req_usd, 6)

        error_diagnostics = [
            {
                "index": r.index,
                "prompt_type": r.prompt_type,
                "prompt": r.prompt,
                "status_code": r.status_code,
                "url": r.url,
                "retries": r.retries,
                "exception_type": r.exception_type,
                "exception_message": r.exception_message,
                "relevant_headers": r.relevant_headers,
                "response_body": r.response_body,
            }
            for r in errors
        ]

        results_data: dict[str, Any] = {
            "metadata": {
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "url": self.url,
                "model": self.model,
                "concurrency": self.concurrency,
                "total_requests_configured": self.total_requests,
                "total_duration_seconds": round(duration_sec, 2),
                "requests_per_second": round(total_reqs / duration_sec, 2) if duration_sec > 0 else 0.0,
                "max_retries": self.max_retries,
            },
            "summary": {
                "total_requests": total_reqs,
                "successful_requests": len(successful_reqs),
                "error_requests": len(errors),
                "total_retries": total_retries,
                "cache_misses": len(misses),
                "exact_hits": len(exact_hits),
                "semantic_hits": len(semantic_hits),
                "total_hits": total_hits,
                "overall_hit_rate_pct": round(overall_hit_rate, 2),
                "exact_hit_rate_pct": round(exact_hit_rate, 2),
                "semantic_hit_rate_pct": round(semantic_hit_rate, 2),
            },
            "latency_ms": {
                "overall": asdict(overall_percentiles),
                "miss": asdict(miss_percentiles),
                "exact_hit": asdict(exact_percentiles),
                "semantic_hit": asdict(semantic_percentiles),
            },
            "estimated_groq_pricing_usd": {
                "input_price_per_1m": self.input_price_per_1m,
                "output_price_per_1m": self.output_price_per_1m,
                "cost_per_request_usd": round(cost_per_req_usd, 6),
                "total_cost_without_cache_usd": estimated_total_cost_without_cache_usd,
                "actual_cost_with_cache_usd": estimated_actual_cost_usd,
                "estimated_cost_savings_usd": estimated_cost_savings_usd,
            },
            "error_diagnostics": error_diagnostics,
            "convergence_curve": [asdict(cp) for cp in self.convergence_curve],
        }

        self.save_reports(results_data)
        return results_data

    def save_reports(self, data: dict[str, Any]) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        json_path = self.output_dir / "results.json"
        report_path = self.output_dir / "report.md"

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        meta = data["metadata"]
        summary = data["summary"]
        lat = data["latency_ms"]
        pricing = data["estimated_groq_pricing_usd"]

        report_md = f"""# Stage 7 â€” Load Test Benchmark Report

**Executed:** {meta["timestamp"]}  
**Target Endpoint:** `{meta["url"]}`  
**Model:** `{meta["model"]}`  
**Concurrency:** `{meta["concurrency"]}` workers  
**Total Duration:** {meta["total_duration_seconds"]} seconds ({meta["requests_per_second"]} req/s)  

---

## 1. Summary Metrics

| Metric | Count / Value | Percentage |
| :--- | :--- | :--- |
| **Total Requests** | {summary["total_requests"]} | 100.0% |
| **Cache Misses** | {summary["cache_misses"]} | {100.0 - summary["overall_hit_rate_pct"]:.2f}% |
| **Exact Cache Hits** | {summary["exact_hits"]} | {summary["exact_hit_rate_pct"]}% |
| **Semantic Cache Hits** | {summary["semantic_hits"]} | {summary["semantic_hit_rate_pct"]}% |
| **Total Cache Hits** | **{summary["total_hits"]}** | **{summary["overall_hit_rate_pct"]}%** |
| **Error Requests** | {summary["error_requests"]} | {summary["error_requests"] / summary["total_requests"] * 100:.2f}% |
| **Total Retries** | {summary["total_retries"]} | - |

---

## 2. Latency Breakdown (milliseconds)

| Outcome Category | P50 (ms) | P95 (ms) | P99 (ms) | Min (ms) | Max (ms) | Avg (ms) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Cache MISS** (Provider Call) | {lat["miss"]["p50"]} | {lat["miss"]["p95"]} | {lat["miss"]["p99"]} | {lat["miss"]["min"]} | {lat["miss"]["max"]} | {lat["miss"]["avg"]} |
| **Exact HIT** | {lat["exact_hit"]["p50"]} | {lat["exact_hit"]["p95"]} | {lat["exact_hit"]["p99"]} | {lat["exact_hit"]["min"]} | {lat["exact_hit"]["max"]} | {lat["exact_hit"]["avg"]} |
| **Semantic HIT** | {lat["semantic_hit"]["p50"]} | {lat["semantic_hit"]["p95"]} | {lat["semantic_hit"]["p99"]} | {lat["semantic_hit"]["min"]} | {lat["semantic_hit"]["max"]} | {lat["semantic_hit"]["avg"]} |
| **Overall Workload** | **{lat["overall"]["p50"]}** | **{lat["overall"]["p95"]}** | **{lat["overall"]["p99"]}** | **{lat["overall"]["min"]}** | **{lat["overall"]["max"]}** | **{lat["overall"]["avg"]}** |

---

## 3. Estimated Groq Financial Savings

*Note: Cost savings are estimated based on Groq token pricing ($0.59 / 1M input tokens, $0.79 / 1M output tokens).*

- **Cost Without Caching:** ${pricing["total_cost_without_cache_usd"]} USD
- **Actual Upstream Cost:** ${pricing["actual_cost_with_cache_usd"]} USD
- **Estimated Savings (USD):** **${pricing["estimated_cost_savings_usd"]} USD**
- **Cost Reduction Percentage:** **{summary["overall_hit_rate_pct"]}%**

---

## 4. Cache Hit-Rate Convergence Curve

The hit rate converges as repeated and semantically equivalent queries populate the vector cache:

| Request Step | Cumulative Hits | Cumulative Misses | Hit Rate (%) |
| :--- | :--- | :--- | :--- |
"""
        for cp in data["convergence_curve"]:
            report_md += f"| {cp['request_count']} | {cp['cumulative_hits']} | {cp['cumulative_misses']} | {cp['hit_rate_pct']}% |\n"

        if data.get("error_diagnostics"):
            report_md += "\n---\n\n## 5. Diagnostic Log for Failed Requests (ERROR)\n\n"
            report_md += "| Request # | Status | Retries | Exception | URL | Response Body / Error |\n"
            report_md += "| :--- | :--- | :--- | :--- | :--- | :--- |\n"
            for err in data["error_diagnostics"]:
                exc_str = f"{err['exception_type']}: {err['exception_message']}" if err.get("exception_type") else "None"
                body_str = (err.get("response_body") or "").replace("\n", " ")[:150]
                report_md += f"| {err['index']} | {err['status_code']} | {err['retries']} | {exc_str} | `{err['url']}` | `{body_str}` |\n"

        report_md += """
---
*Report generated automatically by `load_test/runner.py`.*
"""

        with open(report_path, "w", encoding="utf-8") as f:
            f.write(report_md)

        logger.info("Saved machine-readable JSON to %s", json_path)
        logger.info("Saved human-readable report to %s", report_path)


def main():
    parser = argparse.ArgumentParser(description="DÃ©jÃ  Vu Stage 7 Load Test Runner")
    parser.add_argument("--url", default="http://localhost:8000/v1/chat/completions", help="API endpoint URL")
    parser.add_argument("--total-requests", type=int, default=2000, help="Total requests to execute")
    parser.add_argument("--concurrency", type=int, default=20, help="Concurrent worker count")
    parser.add_argument("--model", default="llama-3.3-70b-versatile", help="Model ID")
    parser.add_argument("--input-price", type=float, default=0.59, help="Groq input price per 1M tokens (USD)")
    parser.add_argument("--output-price", type=float, default=0.79, help="Groq output price per 1M tokens (USD)")
    parser.add_argument("--output-dir", default="load_test/results", help="Directory for output reports")
    parser.add_argument("--max-retries", type=int, default=5, help="Maximum retries for transient HTTP errors (502/503/504)")
    parser.add_argument("--backoff-factor", type=float, default=0.5, help="Base exponential backoff factor in seconds")

    args = parser.parse_args()

    runner = LoadTestRunner(
        url=args.url,
        total_requests=args.total_requests,
        concurrency=args.concurrency,
        model=args.model,
        input_price_per_1m=args.input_price,
        output_price_per_1m=args.output_price,
        output_dir=args.output_dir,
        max_retries=args.max_retries,
        backoff_factor=args.backoff_factor,
    )

    asyncio.run(runner.run())


if __name__ == "__main__":
    main()


