"""Qwen3-TTS streaming backend."""

from typing import Any

__all__ = ["create_app"]


def __getattr__(name: str) -> Any:
    """Keep the public app factory lazy so ``python -m`` tools stay quiet."""
    if name == "create_app":
        from .app import create_app

        return create_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
