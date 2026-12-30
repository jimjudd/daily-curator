# ABOUTME: The small interface the curator needs from the TV: upload, select, change matte and delete.
# ABOUTME: server.py implements it with Docent's own TV connection, so this package never imports server.py.
from __future__ import annotations

from typing import Protocol


class TvError(Exception):
    """The TV could not be reached, or refused the request."""


class Tv(Protocol):
    async def upload(self, image: bytes, matte_id: str) -> str:
        """Send a JPEG to the TV with a matte (``none`` for no matte) and return its content id."""

    async def select(self, content_id: str) -> None:
        """Show a picture that is on the TV."""

    async def change_matte(self, content_id: str, matte_id: str) -> None:
        """Give a picture on the TV another matte."""

    async def delete(self, content_ids: list[str]) -> None:
        """Remove pictures from the TV."""
