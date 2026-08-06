"""
Embedding generation via a local sentence-transformers model (FR1.2).

Model: all-MiniLM-L6-v2
- Free, open-source, runs locally -- no API key, no network call.
- 384-dimension output vectors.
- Loaded once at process startup and reused for every request.

Usage (once implemented):
    from app.core.embeddings import embed_text
    vector = embed_text("What is Python?")
"""

from sentence_transformers import SentenceTransformer

MODEL_NAME = "all-MiniLM-L6-v2"
EMBEDDING_MODEL_VERSION = "minilm-l6-v2-v1"  # used for versioned index tagging (FR6.1)

# Loaded once at import time -- avoid reloading per-request.
_model = SentenceTransformer(MODEL_NAME)


def embed_text(text: str) -> list[float]:
    """Convert normalized prompt text into a 384-dim embedding vector."""
    vector = _model.encode(text, normalize_embeddings=True)
    return vector.tolist()
