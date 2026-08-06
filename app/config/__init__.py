"""
Configuration package for the Déjà Vu application layer.

Re-exports the public API surface so callers use:
    from app.config import get_settings, ApiSettings
instead of reaching into submodules directly.
"""

from app.config.api_settings import ApiSettings, get_settings

__all__ = ["ApiSettings", "get_settings"]
