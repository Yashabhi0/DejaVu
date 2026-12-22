"""
Embedding Version Migration & Re-embedding Service (FR6.3, FR6.5).

Single responsibility: orchestrate scanning valuable entries from an old index,
re-embedding their original prompts using the current active embedding model,
writing the updated entries to the active versioned index, and optionally
dropping the old index safely.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.embeddings import embed_text
from app.core.normalization import normalize_text
from app.store.redis_client import get_redis_client
from app.store.vector_store import (
    drop_index_and_keys,
    get_current_index_name,
    store_entry,
)

logger = logging.getLogger(__name__)


def _decode(val: object) -> str:
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return str(val) if val is not None else ""


def _to_int(val: object) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def scan_old_index_entries(old_index_name: str, min_hit_count: int = 0) -> list[dict[str, Any]]:
    """Scan Redis keys under old_index_name prefix and extract metadata for entries matching min_hit_count."""
    redis_client = get_redis_client()
    prefix = f"{old_index_name}:*"
    cursor = 0
    records: list[dict[str, Any]] = []

    while True:
        cursor, keys = redis_client.scan(cursor, match=prefix.encode("utf-8"), count=500)
        for redis_key in keys:
            raw = redis_client.hgetall(redis_key)
            if not raw:
                continue

            # Convert bytes keys to str dict
            hash_data = {_decode(k): v for k, v in raw.items()}
            cache_key = _decode(hash_data.get("cache_key"))
            original_prompt = _decode(hash_data.get("original_prompt"))
            response_text = _decode(hash_data.get("response_text"))
            hit_count = _to_int(hash_data.get("hit_count"))
            ttl_seconds = _to_int(hash_data.get("ttl_seconds", 86400))
            input_tokens = _to_int(hash_data.get("input_tokens", 0))
            output_tokens = _to_int(hash_data.get("output_tokens", 0))

            if not original_prompt or not response_text:
                continue

            if hit_count >= min_hit_count:
                records.append({
                    "cache_key": cache_key,
                    "original_prompt": original_prompt,
                    "response_text": response_text,
                    "hit_count": hit_count,
                    "ttl_seconds": ttl_seconds,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                })

        if cursor == 0:
            break

    logger.info(
        "Scanned %d matching entries (hit_count >= %d) from old index '%s'",
        len(records),
        min_hit_count,
        old_index_name,
    )
    return records


def reembed_and_migrate(
    records: list[dict[str, Any]],
    target_index_name: str | None = None,
) -> int:
    """Re-embed prompts using current embedding model and write entries to active index (FR6.3)."""
    migrated_count = 0
    target_index = target_index_name or get_current_index_name()

    for item in records:
        try:
            norm_prompt = normalize_text(item["original_prompt"])
            new_embedding = embed_text(norm_prompt)

            store_entry(
                cache_key=item["cache_key"],
                embedding=new_embedding,
                response_text=item["response_text"],
                original_prompt=item["original_prompt"],
                ttl_seconds=item.get("ttl_seconds", 86400),
                input_tokens=item.get("input_tokens"),
                output_tokens=item.get("output_tokens"),
                target_index_name=target_index,
            )
            migrated_count += 1
        except Exception as exc:
            logger.error("Failed to re-embed cache_key '%s': %s", item.get("cache_key"), exc)

    logger.info("Successfully re-embedded and migrated %d entries into index '%s'", migrated_count, target_index)
    return migrated_count


def run_migration(
    old_index_name: str,
    min_hit_count: int = 0,
    drop_old_index_after: bool = False,
) -> dict[str, Any]:
    """Execute complete migration workflow (FR6.1-FR6.5).

    Workflow:
      old index -> scan valuable entries -> re-embed with current model -> store in current index -> optional drop old.
    """
    current_index = get_current_index_name()
    if old_index_name == current_index:
        raise ValueError(f"Old index name cannot be identical to current active index: '{current_index}'")

    entries = scan_old_index_entries(old_index_name=old_index_name, min_hit_count=min_hit_count)
    migrated_count = reembed_and_migrate(records=entries, target_index_name=current_index)

    dropped = False
    if drop_old_index_after:
        dropped = drop_index_and_keys(old_index_name)

    return {
        "status": "completed",
        "old_index_name": old_index_name,
        "new_index_name": current_index,
        "total_scanned": len(entries),
        "total_migrated": migrated_count,
        "dropped_old_index": dropped,
    }
