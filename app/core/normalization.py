"""Prompt normalization before embedding (FR1.1)."""

import re


def normalize_text(text: str) -> str:
    """
    Normalize prompt text before embedding.

    Steps:
    - Lowercase
    - Strip leading/trailing whitespace
    - Collapse repeated whitespace to a single space
    - Collapse repeated punctuation to a single character (e.g. "??" -> "?")

    Empty string in -> empty string out. No stopword or stemming removal.
    """
    if not text:
        return ""

    text = text.lower()
    text = re.sub(r'([^\w\s])\1+', r'\1', text)  # collapse repeated punctuation
    text = re.sub(r'\s+', ' ', text)              # collapse whitespace
    text = text.strip()

    return text
