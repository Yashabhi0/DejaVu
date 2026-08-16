"""
Abstract provider interface and shared response model.

Single responsibility: define the contract that every LLM provider
implementation must satisfy, and the ProviderResponse shape that
normalises all provider outputs — including errors — into one type
before they leave the providers package.

Every provider must:
  - Accept a ChatCompletionRequest.
  - Return a ProviderResponse for non-streaming calls.
  - Yield str chunks for streaming calls, then return a ProviderResponse
    representing the fully-accumulated reply (for cache storage).
  - NEVER let raw SDK objects or exceptions escape the implementation.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import AsyncGenerator

from pydantic import BaseModel, Field

from app.models.chat import ChatCompletionRequest


class ProviderResponse(BaseModel):
    """Normalised result from any LLM provider call, including error states."""

    content: str = Field(
        ...,
        description="Full assistant reply text, or error description when is_error=True.",
    )
    finish_reason: str = Field(
        ...,
        description=(
            "Why generation stopped: 'stop', 'length', 'tool_calls', "
            "'error', or 'rate_limit_error'."
        ),
    )
    is_error: bool = Field(
        default=False,
        description="True when the provider returned an error; content holds the message.",
    )
    input_tokens: int | None = Field(
        default=None,
        description="Number of input tokens used (from provider usage). None if unavailable.",
    )
    output_tokens: int | None = Field(
        default=None,
        description="Number of output tokens generated (from provider usage). None if unavailable.",
    )

    model_config = {"frozen": True}


class BaseProvider(ABC):
    """Abstract base class for all LLM provider integrations."""

    @abstractmethod
    async def chat(self, request: ChatCompletionRequest) -> ProviderResponse:
        """Send a non-streaming chat request and return a normalised response."""
        ...

    @abstractmethod
    def chat_stream(
        self, request: ChatCompletionRequest
    ) -> AsyncGenerator[str, None]:
        """Yield raw text chunks; caller accumulates and stores after the stream ends."""
        ...
