"""
Admin endpoint request/response schemas.

Single responsibility: define the wire shapes for cache-administration
operations. These models are pure data contracts — no cache logic, no
imports from app.core or app.store.

ThresholdTest shapes are marked PROVISIONAL — the exact fields depend
on the cache_service.threshold_test() signature to be confirmed with
Person A before Phase 6.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


# ── Cache invalidation ──────────────────────────────────────────────────


class InvalidateRequest(BaseModel):
    """Request body for POST /admin/cache/invalidate.

    At least one targeting field must be provided; all-None is rejected.
    """

    prefix: str | None = Field(
        default=None,
        description="Invalidate all cache entries whose key starts with this prefix.",
    )
    tag: str | None = Field(
        default=None,
        description="Invalidate all cache entries carrying this tag.",
    )
    model: str | None = Field(
        default=None,
        description="Invalidate all cache entries produced by this model ID.",
    )
    system_prompt_hash: str | None = Field(
        default=None,
        description="Invalidate all entries associated with this hashed system prompt.",
    )

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def at_least_one_field_required(self) -> "InvalidateRequest":
        """Reject requests where every targeting field is None."""
        if all(
            v is None
            for v in (self.prefix, self.tag, self.model, self.system_prompt_hash)
        ):
            raise ValueError(
                "At least one of prefix, tag, model, or system_prompt_hash must be provided."
            )
        return self


class InvalidateResponse(BaseModel):
    """Response body for POST /admin/cache/invalidate."""

    status: str = Field(
        default="invalidation_requested",
        description=(
            "Acknowledgement that the invalidation request was accepted. "
            "Does not guarantee a specific count of evicted entries."
        ),
    )
    criteria: dict[str, str | None] = Field(
        ...,
        description="Echo of the targeting criteria that were applied.",
    )

    model_config = {"extra": "forbid"}


# ── Threshold testing ───────────────────────────────────────────────────
# PROVISIONAL — field names and types mirror the most likely signature for
# cache_service.threshold_test(). Confirm with Person A before Phase 6.


class ThresholdTestRequest(BaseModel):
    """Request body for POST /admin/cache/threshold-test.

    PROVISIONAL: fields will be updated once Person A confirms the
    cache_service.threshold_test() signature.
    """

    prompt: str = Field(
        ...,
        min_length=1,
        description="The query prompt to test against the cache index.",
    )
    candidate_threshold: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="The similarity threshold to evaluate (0.0–1.0).",
    )
    model: str | None = Field(
        default=None,
        description="Restrict the test to entries from this model ID. None means all models.",
    )

    model_config = {"extra": "ignore"}


class ThresholdTestResponse(BaseModel):
    """Response body for POST /admin/cache/threshold-test.

    PROVISIONAL: fields will be updated once Person A confirms the
    cache_service.threshold_test() signature.
    """

    would_hit: bool = Field(
        ...,
        description="True if the given threshold would produce a cache hit for this prompt.",
    )
    best_similarity_score: float | None = Field(
        default=None,
        description="Highest cosine similarity found among candidate entries, or None if index empty.",
    )
    matched_prompt_preview: str | None = Field(
        default=None,
        description="Truncated text of the best-matching cached prompt, for human review.",
    )

    model_config = {"extra": "ignore"}
