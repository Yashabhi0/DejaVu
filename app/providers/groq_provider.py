"""
Groq API integration -- forwards requests on cache miss (FR2.3).

Single responsibility: wrap the Groq async SDK, implement both non-streaming
and streaming chat, and normalise every SDK response and every SDK exception
into a ProviderResponse before returning. Nothing from the Groq SDK escapes
this module.
"""

from __future__ import annotations

import logging
from typing import AsyncGenerator

from groq import APIConnectionError, APIStatusError, APITimeoutError, AsyncGroq, RateLimitError
from groq.types.chat import ChatCompletion

from app.models.chat import ChatCompletionRequest
from app.providers.base import BaseProvider, ProviderResponse

logger = logging.getLogger(__name__)


def _build_messages(request: ChatCompletionRequest) -> list[dict[str, str]]:
    """Convert ChatMessage list into the plain-dict format the Groq SDK expects."""
    return [
        {k: v for k, v in msg.model_dump().items() if v is not None}
        for msg in request.messages
    ]


def _build_kwargs(request: ChatCompletionRequest) -> dict:
    """Build optional keyword arguments for the Groq SDK call, omitting None values."""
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
    """Extract content, finish_reason, and token usage from a completed Groq ChatCompletion."""
    choice = completion.choices[0]
    content = choice.message.content or ""
    finish_reason = choice.finish_reason or "stop"
    
    # Extract token usage if available
    input_tokens = None
    output_tokens = None
    if hasattr(completion, 'usage') and completion.usage is not None:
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
    """Construct a ProviderResponse that represents a provider-level error."""
    logger.error("Groq provider error [%s]: %s", finish_reason, message)
    return ProviderResponse(content=message, finish_reason=finish_reason, is_error=True)


class GroqProvider(BaseProvider):
    """Groq AsyncClient wrapper that satisfies the BaseProvider contract."""

    def __init__(self, api_key: str) -> None:
        """Initialise the async Groq client with the supplied API key."""
        self._client = AsyncGroq(api_key=api_key)

    async def chat(self, request: ChatCompletionRequest) -> ProviderResponse:
        """Send a non-streaming chat request to Groq and return a normalised response."""
        try:
            completion: ChatCompletion = await self._client.chat.completions.create(
                model=request.model,
                messages=_build_messages(request),  # type: ignore[arg-type]
                stream=False,
                n=request.n,
                **_build_kwargs(request),
            )
            logger.info("Groq chat completion received for model=%s", request.model)
            return _normalise_completion(completion)

        except RateLimitError as exc:
            return _error_response(type(exc).__name__, "rate_limit_error")
        except APITimeoutError as exc:
            return _error_response(type(exc).__name__, "timeout_error")
        except APIConnectionError as exc:
            return _error_response(type(exc).__name__, "connection_error")
        except APIStatusError as exc:
            # Use only the numeric status code — never exc.message, which may
            # echo request headers containing the API key.  [SECURITY FIX]
            return _error_response(f"HTTP {exc.status_code}", "api_status_error")
        except Exception as exc:  # noqa: BLE001
            return _error_response(type(exc).__name__, "error")

    async def chat_stream(  # type: ignore[override]
        self, request: ChatCompletionRequest
    ) -> AsyncGenerator[str, None]:
        """Yield text chunks from a Groq streaming completion; swallow SDK errors as a final chunk."""
        try:
            stream = await self._client.chat.completions.create(
                model=request.model,
                messages=_build_messages(request),  # type: ignore[arg-type]
                stream=True,
                n=1,  # Groq streaming only supports n=1
                **_build_kwargs(request),
            )
            async for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content

        except RateLimitError as exc:
            yield f"[ERROR:rate_limit_error] {type(exc).__name__}"
        except APITimeoutError as exc:
            yield f"[ERROR:timeout_error] {type(exc).__name__}"
        except APIConnectionError as exc:
            yield f"[ERROR:connection_error] {type(exc).__name__}"
        except APIStatusError as exc:
            # Use only the numeric status code — never exc.message, which may
            # echo request headers containing the API key.  [SECURITY FIX]
            yield f"[ERROR:api_status_error] HTTP {exc.status_code}"
        except Exception as exc:  # noqa: BLE001
            yield f"[ERROR:error] {type(exc).__name__}"
