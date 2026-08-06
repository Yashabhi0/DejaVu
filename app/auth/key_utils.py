"""
Hash client API keys for cache scoping -- never store plaintext (FR7.2).

Single responsibility: provide the ONE canonical place where a client-supplied
API key is transformed into a non-reversible digest for storage or scoping.
No other module may hash keys independently.
"""

from __future__ import annotations

import hashlib
import hmac


def hash_api_key(key: str) -> str:
    """Return a hex-encoded SHA-256 digest of the supplied API key.

    Uses hmac.digest with a fixed internal constant to produce a keyed hash,
    preventing length-extension attacks while remaining deterministic for the
    same input. The raw key is never written to any log, response, or storage
    path — only the returned digest should be persisted or compared.
    """
    # The constant below is a domain-separation label, not a secret.
    # Its only purpose is to ensure Déjà Vu digests are distinct from
    # bare sha256 digests of the same value in other systems.
    _DOMAIN = b"dejavu-api-key-v1"
    digest = hmac.new(_DOMAIN, key.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest
