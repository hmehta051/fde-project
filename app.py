"""Vercel entrypoint: Vercel looks for an ASGI ``app`` in this file."""

from samadhan.main import app

__all__ = ["app"]
