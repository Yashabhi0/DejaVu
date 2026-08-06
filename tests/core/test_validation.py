"""Tests for validation.py -- response cacheability rules."""

import pytest

from app.core.validation import is_cacheable
from app.providers.base import ProviderResponse


def test_valid_response_is_cacheable():
    """A complete, non-error response with finish_reason='stop' is cacheable."""
    response = ProviderResponse(
        content="Python is a programming language.",
        finish_reason="stop",
        is_error=False,
    )
    assert is_cacheable(response) is True


def test_error_response_not_cacheable():
    """Error responses (is_error=True) are never cacheable."""
    response = ProviderResponse(
        content="RateLimitError",
        finish_reason="rate_limit_error",
        is_error=True,
    )
    assert is_cacheable(response) is False


def test_length_finish_reason_not_cacheable():
    """Partial completions (finish_reason != 'stop') are not cacheable."""
    response = ProviderResponse(
        content="Python is a pro",
        finish_reason="length",
        is_error=False,
    )
    assert is_cacheable(response) is False


def test_empty_content_not_cacheable():
    """Responses with empty content are not cacheable."""
    response = ProviderResponse(
        content="",
        finish_reason="stop",
        is_error=False,
    )
    assert is_cacheable(response) is False


def test_whitespace_only_content_not_cacheable():
    """Responses with only whitespace content are not cacheable."""
    response = ProviderResponse(
        content="   \n\t  ",
        finish_reason="stop",
        is_error=False,
    )
    assert is_cacheable(response) is False


def test_tool_calls_finish_reason_not_cacheable():
    """Responses with finish_reason='tool_calls' are not cacheable."""
    response = ProviderResponse(
        content='{"function": "get_weather"}',
        finish_reason="tool_calls",
        is_error=False,
    )
    assert is_cacheable(response) is False
