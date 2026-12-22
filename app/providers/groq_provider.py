"""
Groq API integration -- forwards requests on cache miss (FR2.3).

Upstream protection:
- Only one Groq request is active at a time.
- Rate-limit responses are retried inside the provider.
- Exponential backoff prevents repeated immediate retries.
- Cache hits never reach this provider.
"""

from __future__ import annotations

import asyncio
import logging
import random
from typing import AsyncGenerator

from groq import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncGroq,
    RateLimitError,
)
from groq.types.chat import ChatCompletion

from app.models.chat import ChatCompletionRequest
from app.providers.base import BaseProvider, ProviderResponse

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Upstream protection
# ---------------------------------------------------------------------------

# Only one request may be active against Groq at a time.
_GROQ_MAX_CONCURRENT_REQUESTS = 1
_groq_semaphore = asyncio.Semaphore(_GROQ_MAX_CONCURRENT_REQUESTS)

# Retry configuration for upstream rate limiting.
_GROQ_MAX_RETRIES = 2
_GROQ_BASE_BACKOFF_SECONDS = 1.0
_GROQ_MAX_BACKOFF_SECONDS = 8.0


def _build_messages(request: ChatCompletionRequest) -> list[dict[str, str]]:
    """Convert ChatMessage objects to the plain dict format Groq expects."""
    return [
        {k: v for k, v in msg.model_dump().items() if v is not None}
        for msg in request.messages
    ]


def _build_kwargs(request: ChatCompletionRequest) -> dict:
    """Build optional Groq arguments, omitting None values."""
    optional: dict = {}

    if request.temperature is not None:
        optional["temperature"] = request.temperature

    if request.max_tokens is not None:
        optional["max_tokens"] = request.max_tokens

    if request.top_p is not None:
        optional["top_p"] = request.top_p

    if request.stop is not None:
        optional["stop"] = request.stop

    if request.user is not None:
        optional["user"] = request.user

    return optional


def _normalise_completion(completion: ChatCompletion) -> ProviderResponse:
    """Convert a Groq ChatCompletion into the application's ProviderResponse."""
    choice = completion.choices[0]

    content = choice.message.content or ""
    finish_reason = choice.finish_reason or "stop"

    input_tokens = None
    output_tokens = None

    if hasattr(completion, "usage") and completion.usage is not None:
        input_tokens = completion.usage.prompt_tokens
        output_tokens = completion.usage.completion_tokens

    return ProviderResponse(
        content=content,
        finish_reason=finish_reason,
        is_error=False,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _error_response(message: str, finish_reason: str) -> ProviderResponse:
    """Construct a provider-level error response."""
    logger.error(
        "Groq provider error [%s]: %s",
        finish_reason,
        message,
    )

    return ProviderResponse(
        content=message,
        finish_reason=finish_reason,
        is_error=True,
    )


def _retry_delay(attempt: int, exc: RateLimitError | None = None) -> float:
    """Return the upstream retry delay when available, otherwise use backoff."""
    if exc is not None:
        try:
            retry_after = exc.response.headers.get("retry-after")
            if retry_after:
                delay = float(retry_after)
                if delay >= 0:
                    return min(delay, _GROQ_MAX_BACKOFF_SECONDS)
        except (AttributeError, TypeError, ValueError):
            pass

    delay = min(
        _GROQ_BASE_BACKOFF_SECONDS * (2**attempt),
        _GROQ_MAX_BACKOFF_SECONDS,
    )

    return delay + random.uniform(0.0, 0.3)


class GroqProvider(BaseProvider):
    """Groq AsyncClient wrapper with upstream queueing and rate-limit retries."""

    def __init__(self, api_key: str) -> None:
        """Initialise the async Groq client."""
        self._client = AsyncGroq(api_key=api_key)

    async def _chat_with_retry(
        self,
        request: ChatCompletionRequest,
    ) -> ProviderResponse:
        """
        Perform one Groq request with provider-side rate-limit retry handling.
        Semaphore is held ONLY during the API call so waiting/sleeping on retries
        does not block other requests unnecessarily.
        """
        for attempt in range(_GROQ_MAX_RETRIES + 1):
            try:
                async with _groq_semaphore:
                    logger.debug(
                        "Acquired Groq concurrency slot for model=%s (attempt %d)",
                        request.model,
                        attempt + 1,
                    )
                    completion: ChatCompletion = (
                        await self._client.chat.completions.create(
                            model=request.model,
                            messages=_build_messages(request),
                            stream=False,
                            n=request.n,
                            **_build_kwargs(request),
                        )
                    )

                logger.info(
                    "Groq chat completion received for model=%s",
                    request.model,
                )

                return _normalise_completion(completion)

            except RateLimitError as exc:
                if attempt >= _GROQ_MAX_RETRIES:
                    logger.error(
                        "Groq rate limit persisted after %d retries",
                        _GROQ_MAX_RETRIES,
                    )

                    return _error_response(
                        type(exc).__name__,
                        "rate_limit_error",
                    )

                delay = _retry_delay(attempt, exc)

                logger.warning(
                    "Groq rate limit on attempt %d/%d. "
                    "Waiting %.2fs before retry (semaphore released).",
                    attempt + 1,
                    _GROQ_MAX_RETRIES + 1,
                    delay,
                )

                await asyncio.sleep(delay)

            except APITimeoutError as exc:
                return _error_response(
                    type(exc).__name__,
                    "timeout_error",
                )

            except APIConnectionError as exc:
                return _error_response(
                    type(exc).__name__,
                    "connection_error",
                )

            except APIStatusError as exc:
                return _error_response(
                    f"HTTP {exc.status_code}",
                    "api_status_error",
                )

            except Exception as exc:  # noqa: BLE001
                return _error_response(
                    type(exc).__name__,
                    "error",
                )

        return _error_response(
            "Unexpected retry state",
            "error",
        )

    async def chat(
        self,
        request: ChatCompletionRequest,
    ) -> ProviderResponse:
        """
        Send a non-streaming request to Groq.

        Cache misses wait for the single upstream slot. If Groq rate-limits
        the request, the provider waits and retries before returning an error.
        """
        return await self._chat_with_retry(request)

    async def chat_stream(
        self,
        request: ChatCompletionRequest,
    ) -> AsyncGenerator[str, None]:
        """
        Stream a Groq completion while using the same upstream concurrency gate.
        """
        for attempt in range(_GROQ_MAX_RETRIES + 1):
            try:
                async with _groq_semaphore:
                    stream = await self._client.chat.completions.create(
                        model=request.model,
                        messages=_build_messages(request),
                        stream=True,
                        n=1,
                        **_build_kwargs(request),
                    )

                async for chunk in stream:
                    if (
                        chunk.choices
                        and chunk.choices[0].delta.content
                    ):
                        yield chunk.choices[0].delta.content

                return

            except RateLimitError as exc:
                if attempt >= _GROQ_MAX_RETRIES:
                    yield (
                        f"[ERROR:rate_limit_error] "
                        f"{type(exc).__name__}"
                    )
                    return

                delay = _retry_delay(attempt, exc)

                logger.warning(
                    "Groq streaming rate limit on attempt %d/%d. "
                    "Waiting %.2fs before retry (semaphore released).",
                    attempt + 1,
                    _GROQ_MAX_RETRIES + 1,
                    delay,
                )

                await asyncio.sleep(delay)

            except APITimeoutError as exc:
                yield f"[ERROR:timeout_error] {type(exc).__name__}"
                return

            except APIConnectionError as exc:
                yield f"[ERROR:connection_error] {type(exc).__name__}"
                return

            except APIStatusError as exc:
                yield (
                    f"[ERROR:api_status_error] "
                    f"HTTP {exc.status_code}"
                )
                return

            except Exception as exc:  # noqa: BLE001
                yield f"[ERROR:error] {type(exc).__name__}"
                return
