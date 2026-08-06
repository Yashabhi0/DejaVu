"""
Locust load test for the Déjà Vu semantic cache proxy (FR5.2).

Sends a sustained mixed workload of repeated and unique prompts to drive
cache hits/near-hits and guaranteed misses, targeting 2 000+ total requests.

─────────────────────────────────────────────────────────────────────────
PREREQUISITES
  1. The full stack must be running:
       docker-compose up --build
  2. Locust must be installed in your local environment (not inside the
     container):
       pip install locust==2.32.3
     (or match the version in your dev requirements)

RECOMMENDED CLI INVOCATION

  Headless run (2 000+ requests, ~2 min):
    locust -f load_test/locustfile.py \\
           --host=http://localhost:8000 \\
           --users=50 \\
           --spawn-rate=5 \\
           --run-time=2m \\
           --headless \\
           --csv=load_test/results/run

  Interactive web UI (navigate to http://localhost:8089 after starting):
    locust -f load_test/locustfile.py --host=http://localhost:8000

  With 50 users at ~20 req/s average, a 2-minute run yields ~2 400 requests.
  Increase --users or --run-time to drive higher totals.

X-CACHE HEADER TRACKING
  The proxy sets X-Cache: HIT or X-Cache: MISS on every non-streaming
  response.  Locust does not have a first-class "custom tag per response"
  API that persists in its built-in stats table, so we record the header
  using Locust's event system (request event) and log it at DEBUG level.
  To see per-request cache outcomes, run with --loglevel=DEBUG.
  Aggregate hit/miss counts are printed to the console at the end of each
  run via the test_stop event.

─────────────────────────────────────────────────────────────────────────
"""

from __future__ import annotations

import logging
import random
import string
import uuid
from typing import Any

from locust import HttpUser, between, events, task

logger = logging.getLogger(__name__)

# ── Prompt pool (weight-3 task draws from here) ─────────────────────────
# 20 semantically varied but topically related prompts. After the first
# pass through the cache is warm, subsequent draws of the same or a
# semantically close prompt should generate HIT or near-hit traffic.
_PROMPT_POOL: list[str] = [
    "What is the capital of France?",
    "Tell me the capital city of France.",
    "Which city serves as the capital of France?",
    "What is Python?",
    "Can you explain what Python programming language is?",
    "Give me a brief overview of the Python language.",
    "How does garbage collection work in Java?",
    "Explain Java garbage collection.",
    "What is the difference between SQL and NoSQL databases?",
    "Compare SQL and NoSQL databases.",
    "What are the main benefits of using Docker?",
    "Why should I use Docker containers?",
    "Explain the concept of machine learning in simple terms.",
    "What is machine learning?",
    "How does HTTPS work?",
    "Can you explain how TLS/HTTPS encryption works?",
    "What is a REST API?",
    "Describe what a RESTful API is.",
    "What is the difference between a thread and a process?",
    "Explain threads vs processes in operating systems.",
]

# ── Shared counters for the test_stop summary ───────────────────────────
_hit_count: int = 0
_miss_count: int = 0
_no_header_count: int = 0


# ── Locust event hooks ───────────────────────────────────────────────────


@events.request.add_listener
def _on_request(
    request_type: str,
    name: str,
    response_time: float,
    response_length: int,
    response: Any,
    context: dict,
    exception: Exception | None,
    **kwargs: Any,
) -> None:
    """Read X-Cache header from every completed request and tally outcomes."""
    global _hit_count, _miss_count, _no_header_count

    if exception is not None or response is None:
        return

    x_cache: str = getattr(response, "headers", {}).get("x-cache", "").upper()

    if x_cache == "HIT":
        _hit_count += 1
        logger.debug("X-Cache: HIT  |  %s %s  %.0f ms", request_type, name, response_time)
    elif x_cache == "MISS":
        _miss_count += 1
        logger.debug("X-Cache: MISS |  %s %s  %.0f ms", request_type, name, response_time)
    else:
        # Header absent (e.g. streaming, error, or middleware strip).
        _no_header_count += 1


@events.test_stop.add_listener
def _on_test_stop(environment: Any, **kwargs: Any) -> None:
    """Print cache hit/miss summary when the Locust run ends."""
    total = _hit_count + _miss_count + _no_header_count
    hit_rate = (_hit_count / total * 100) if total > 0 else 0.0
    logger.info(
        "\n"
        "════════════════════════════════════════\n"
        " Déjà Vu load-test X-Cache summary\n"
        "────────────────────────────────────────\n"
        " HIT          : %d\n"
        " MISS         : %d\n"
        " No header    : %d\n"
        " Total tracked: %d\n"
        " Hit rate     : %.1f%%\n"
        "════════════════════════════════════════",
        _hit_count,
        _miss_count,
        _no_header_count,
        total,
        hit_rate,
    )


# ── Helper ───────────────────────────────────────────────────────────────


def _unique_prompt() -> str:
    """Generate a unique prompt that will never match anything in the cache."""
    token = "".join(random.choices(string.ascii_lowercase + string.digits, k=12))
    return f"Explain the concept of {token}-{uuid.uuid4().hex[:8]} in detail."


def _chat_body(prompt: str, *, system: str | None = None) -> dict:
    """Build a ChatCompletionRequest-compatible JSON body."""
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    return {
        "model": "llama3-8b-8192",
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 256,
    }


# ── User ─────────────────────────────────────────────────────────────────


class ProxyUser(HttpUser):
    """Simulated user sending chat completions through the semantic cache proxy."""

    # Think-time between tasks: 0.5–2 s, approximates realistic pacing.
    wait_time = between(0.5, 2.0)

    # ── Task 1 (weight 3): repeated prompts → drives cache hits / near-hits
    @task(3)
    def send_pool_prompt(self) -> None:
        """Send a prompt drawn randomly from the fixed pool to exploit the cache."""
        prompt = random.choice(_PROMPT_POOL)
        body = _chat_body(prompt)

        with self.client.post(
            "/v1/chat/completions",
            json=body,
            name="POST /v1/chat/completions [pool]",
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            elif resp.status_code == 502:
                # Provider error — mark as failure but don't abort the test.
                resp.failure(f"Provider error 502: {resp.text[:120]}")
            else:
                resp.failure(f"Unexpected {resp.status_code}: {resp.text[:120]}")

    # ── Task 2 (weight 1): unique prompts → guaranteed cache misses
    @task(1)
    def send_unique_prompt(self) -> None:
        """Send a fully unique prompt that is guaranteed to miss the cache."""
        prompt = _unique_prompt()
        body = _chat_body(prompt)

        with self.client.post(
            "/v1/chat/completions",
            json=body,
            name="POST /v1/chat/completions [unique]",
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            elif resp.status_code == 502:
                resp.failure(f"Provider error 502: {resp.text[:120]}")
            else:
                resp.failure(f"Unexpected {resp.status_code}: {resp.text[:120]}")
