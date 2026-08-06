"""
POST /v1/chat/completions -- Groq-compatible drop-in endpoint (FR2).

Single responsibility: accept a request, delegate entirely to
proxy_service.handle_chat() or handle_chat_stream(), set transport-level
headers (X-Cache), and surface provider errors as HTTP 502. Zero
business logic lives here.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.responses import Response

from app.config import ApiSettings, get_settings
from app.models.chat import ChatCompletionRequest, ChatCompletionResponse
from app.providers.groq_provider import GroqProvider
from app.services.proxy_service import handle_chat, handle_chat_stream

logger = logging.getLogger(__name__)

router = APIRouter(tags=["proxy"])


def _get_provider(settings: ApiSettings = Depends(get_settings)) -> GroqProvider:
    """Construct a GroqProvider from the injected settings."""
    return GroqProvider(api_key=settings.groq_api_key.get_secret_value())


@router.post(
    "/v1/chat/completions",
    response_model=ChatCompletionResponse,
    summary="Groq-compatible chat completions with semantic caching",
    responses={502: {"description": "Upstream provider error"}},
)
async def chat_completions(
    request: ChatCompletionRequest,
    settings: ApiSettings = Depends(get_settings),
    provider: GroqProvider = Depends(_get_provider),
) -> Response:
    """Route a chat completion request through the semantic cache proxy."""
    if request.stream:
        stream_gen = await handle_chat_stream(request, provider, settings)

        async def _sse_wrapper():
            """Wrap raw text chunks as SSE data lines."""
            async for chunk in stream_gen:
                yield f"data: {chunk}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(
            _sse_wrapper(),
            media_type="text/event-stream",
            headers={"X-Cache": "MISS"},  # streaming responses are never served from cache
        )

    result = await handle_chat(request, provider, settings)

    if result.response.choices[0].finish_reason in (
        "error",
        "rate_limit_error",
        "timeout_error",
        "connection_error",
        "api_status_error",
    ):
        logger.error(
            "Returning 502 for finish_reason=%s", result.response.choices[0].finish_reason
        )
        return JSONResponse(
            status_code=502,
            content={"error": result.response.choices[0].message.content},
        )

    x_cache = "HIT" if result.cache_hit else "MISS"
    return JSONResponse(
        status_code=200,
        content=result.response.model_dump(),
        headers={"X-Cache": x_cache},
    )
