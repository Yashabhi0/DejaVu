"""Response validation before caching: finish_reason, errors, emptiness (FR2.4).

Single responsibility: determine whether a ProviderResponse is cacheable.

Cacheability rules:
- finish_reason must be "stop" (not "length", "error", "rate_limit_error", etc.)
- is_error must be False
- content must be non-empty after stripping whitespace

Design note: This is intentionally strict. If we cache error responses or
partial completions, users will see stale errors or truncated text. Better
to skip caching and let the next identical request try the provider again.
"""

import logging

from app.providers.base import ProviderResponse

logger = logging.getLogger(__name__)


def is_cacheable(response: ProviderResponse) -> bool:
    """Return True only if this response should be stored in the cache.

    Args:
        response: The provider's normalized response.

    Returns:
        True if the response satisfies all cacheability conditions.
    """
    # Rule 1: Never cache error responses.
    if response.is_error:
        logger.debug("Response not cacheable: is_error=True")
        return False

    # Rule 2: Only cache complete responses (finish_reason="stop").
    # Partial completions due to token limits or other stop conditions
    # should not be cached.
    if response.finish_reason != "stop":
        logger.debug(
            "Response not cacheable: finish_reason=%s", response.finish_reason
        )
        return False

    # Rule 3: Content must be non-empty after stripping whitespace.
    # Empty responses are vacuous and not worth caching.
    if not response.content.strip():
        logger.debug("Response not cacheable: content is empty or whitespace")
        return False

    return True
