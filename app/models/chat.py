"""
Groq/OpenAI-compatible wire schemas for the chat completions API.

Single responsibility: define the external request and response shapes
that /v1/chat/completions accepts and returns. These are pure data
contracts — no business logic, no cache internals, no imports from
app.core or app.store.

Schema reference: https://platform.openai.com/docs/api-reference/chat
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ChatMessage(BaseModel):
    """A single message in a chat conversation turn."""

    role: Literal["system", "user", "assistant", "tool"] = Field(
        ...,
        description="Speaker role for this message.",
    )
    content: str = Field(
        ...,
        description="Text content of the message.",
    )
    name: str | None = Field(
        default=None,
        description="Optional participant name, used when role is 'tool'.",
    )

    model_config = {"extra": "ignore"}


class ChatCompletionRequest(BaseModel):
    """Groq/OpenAI-compatible request body for POST /v1/chat/completions."""

    model: str = Field(
        ...,
        description="Model ID to use, e.g. 'llama3-8b-8192'.",
    )
    messages: list[ChatMessage] = Field(
        ...,
        min_length=1,
        description="Ordered list of conversation messages.",
    )
    temperature: float | None = Field(
        default=None,
        ge=0.0,
        le=2.0,
        description="Sampling temperature. Higher values increase randomness.",
    )
    max_tokens: int | None = Field(
        default=None,
        gt=0,
        description="Maximum number of tokens to generate.",
    )
    top_p: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Nucleus sampling probability mass.",
    )
    stream: bool = Field(
        default=False,
        description="If True, responses are streamed as SSE. Not supported by the cache layer.",
    )
    stop: str | list[str] | None = Field(
        default=None,
        description="Stop sequence(s) at which generation halts.",
    )
    n: int = Field(
        default=1,
        ge=1,
        description="Number of chat completion choices to generate.",
    )
    user: str | None = Field(
        default=None,
        description="Unique end-user identifier for abuse detection.",
    )

    model_config = {"extra": "ignore"}

    @field_validator("messages")
    @classmethod
    def messages_must_not_be_empty(cls, v: list[ChatMessage]) -> list[ChatMessage]:
        """Reject requests that arrive with an empty messages list."""
        if not v:
            raise ValueError("messages must contain at least one entry")
        return v


class UsageStats(BaseModel):
    """Token usage breakdown returned alongside a completion."""

    prompt_tokens: int = Field(..., description="Tokens consumed by the input messages.")
    completion_tokens: int = Field(..., description="Tokens consumed by the generated reply.")
    total_tokens: int = Field(..., description="Sum of prompt and completion tokens.")

    model_config = {"extra": "ignore"}


class ChatCompletionChoice(BaseModel):
    """A single generated completion choice."""

    index: int = Field(..., description="Zero-based index of this choice in the response.")
    message: ChatMessage = Field(..., description="The generated assistant message.")
    finish_reason: str | None = Field(
        default=None,
        description="Reason generation stopped: 'stop', 'length', 'tool_calls', or None.",
    )

    model_config = {"extra": "ignore"}


class ChatCompletionResponse(BaseModel):
    """Groq/OpenAI-compatible response body for POST /v1/chat/completions."""

    id: str = Field(..., description="Unique identifier for this completion, e.g. 'chatcmpl-abc123'.")
    object: Literal["chat.completion"] = Field(
        default="chat.completion",
        description="Object type, always 'chat.completion'.",
    )
    created: int = Field(..., description="Unix timestamp (seconds) when the completion was created.")
    model: str = Field(..., description="Model ID that produced this completion.")
    choices: list[ChatCompletionChoice] = Field(
        ...,
        min_length=1,
        description="List of generated completion choices.",
    )
    usage: UsageStats | None = Field(
        default=None,
        description="Token usage statistics. Absent on cached responses that skip the provider.",
    )
    cached: bool = Field(
        default=False,
        description="True when this response was served from the semantic cache.",
    )

    model_config = {"extra": "ignore"}
