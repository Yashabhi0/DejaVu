"""
Admin endpoint request/response schemas.

Single responsibility: define the wire shapes for cache-administration
operations. These models are pure data contracts — no cache logic, no
imports from app.core or app.store.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator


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


# ── FR3.2 — Cache invalidation by exact key ─────────────────────────────


class InvalidateByKeyRequest(BaseModel):
    """Request body for DELETE /admin/cache/entry/{cache_key} (FR3.2)."""

    # cache_key is taken from the path parameter, not the body.
    # This model is kept for any future JSON-body variant.
    model_config = {"extra": "forbid"}


class InvalidateByKeyResponse(BaseModel):
    """Response body for the invalidate-by-key endpoint."""

    deleted: bool = Field(
        ...,
        description="True if the entry was found and deleted; False if it was not found.",
    )
    cache_key: str = Field(..., description="The cache key that was targeted.")

    model_config = {"extra": "forbid"}


class ClearCacheResponse(BaseModel):
    """Response body for DELETE /admin/cache (full cache clear)."""

    deleted_count: int = Field(
        ...,
        description="Number of cache entries that were removed.",
    )
    status: str = Field(
        default="cache_cleared",
        description="Confirmation that the full cache clear was executed.",
    )

    model_config = {"extra": "forbid"}


# ── FR3.3 — Threshold GET / SET ─────────────────────────────────────────


class ThresholdResponse(BaseModel):
    """Response body for GET /admin/threshold (FR3.3)."""

    threshold: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Current similarity threshold in use for cache lookups.",
    )

    model_config = {"extra": "forbid"}


class ThresholdUpdateRequest(BaseModel):
    """Request body for PUT /admin/threshold (FR3.3)."""

    threshold: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="New similarity threshold to apply immediately (0.0–1.0).",
    )

    model_config = {"extra": "forbid"}

    @field_validator("threshold")
    @classmethod
    def threshold_in_range(cls, v: float) -> float:
        if not (0.0 <= v <= 1.0):
            raise ValueError("threshold must be between 0.0 and 1.0")
        return v


class ThresholdUpdateResponse(BaseModel):
    """Response body for PUT /admin/threshold (FR3.3)."""

    previous: float = Field(..., description="Threshold value before the update.")
    current: float = Field(..., description="Threshold value after the update.")

    model_config = {"extra": "forbid"}


# ── Stage 5 — Embedding Version Migration Models ───────────────────────


class MigrationRunRequest(BaseModel):
    """Request body for POST /admin/migration/run."""

    old_index_name: str = Field(
        ...,
        min_length=1,
        description="Name of the previous vector index to scan and migrate entries from.",
    )
    min_hit_count: int = Field(
        default=0,
        ge=0,
        description="Minimum hit_count threshold to select high-value entries for re-embedding.",
    )
    drop_old_index_after: bool = Field(
        default=False,
        description="Safely drop the old index and purge its keys after successful migration.",
    )

    model_config = {"extra": "forbid"}


class MigrationRunResponse(BaseModel):
    """Response body for POST /admin/migration/run."""

    status: str = Field(..., description="Migration result status.")
    old_index_name: str = Field(..., description="Source old index name.")
    new_index_name: str = Field(..., description="Target active index name.")
    total_scanned: int = Field(..., description="Number of entries matching criteria.")
    total_migrated: int = Field(..., description="Number of entries successfully re-embedded and stored.")
    dropped_old_index: bool = Field(..., description="True if old index was dropped after migration.")

    model_config = {"extra": "forbid"}


class DropIndexResponse(BaseModel):
    """Response body for DELETE /admin/migration/index/{index_name}."""

    status: str = Field(..., description="Drop operation status.")
    dropped_index: str = Field(..., description="Name of the index that was dropped.")

    model_config = {"extra": "forbid"}

