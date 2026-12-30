# ABOUTME: Helpers for the curator tests: real JPEG catalogue entries, a catalogue folder writer and a recording TV.
# ABOUTME: The catalogue files are real JPEGs with real checksums, so downloads and verification behave as in production.
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import zlib
from pathlib import Path

from PIL import Image

NOW = dt.datetime(2027, 1, 15, 7, 0)  # a winter morning in the northern hemisphere


def jpeg(color: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 36), color).save(buffer, "JPEG")
    return buffer.getvalue()


def entry(work_id: str, *, seasons=(), weather=(), tier="a", content=None, colors=None):
    """A catalogue entry and the bytes of its image."""
    body = jpeg((zlib.crc32(work_id.encode()) % 256, 80, 120))
    data = {
        "id": work_id,
        "title": work_id.title(),
        "artist": {"name": "Test Painter"},
        "image": {"file": f"{work_id}.jpg", "sha256": hashlib.sha256(body).hexdigest()},
        "tier": tier,
        "tags": {"seasons": list(seasons), "weather": list(weather)},
        "content": content or {},
        "colors": colors or {"warmth": 0.1},
        "description": {"en": f"A painting called {work_id}."},
    }
    return data, body


def write_catalog(folder: Path, works) -> None:
    """Write catalog.json and images/ for (entry, image bytes) pairs."""
    (folder / "images").mkdir(parents=True, exist_ok=True)
    for data, body in works:
        (folder / "images" / data["image"]["file"]).write_bytes(body)
    (folder / "catalog.json").write_text(json.dumps({"schema_version": 1, "works": [d for d, _ in works]}))


async def no_forecast(config):
    return {}


class RecordingTv:
    """Stands in for the TV in tests of the curator's own logic; the real TV is covered by the tv-marked test."""

    def __init__(self) -> None:
        self.uploads: list[tuple[str, str, bytes]] = []  # content id, matte id, image
        self.selected: list[str] = []
        self.mattes: list[tuple[str, str]] = []
        self.deleted: list[str] = []
        self.fail = False
        self.fail_select_once = False  # opt-in: the next select raises TvError, then selects work again
        self.fail_delete = False  # opt-in: delete raises TvError while this is set

    def _check(self) -> None:
        if self.fail:
            from curator.tv import TvError

            raise TvError("Cannot reach TV")

    async def upload(self, image: bytes, matte_id: str) -> str:
        self._check()
        content_id = f"MY_F{len(self.uploads) + 1:04d}"
        self.uploads.append((content_id, matte_id, image))
        return content_id

    async def select(self, content_id: str) -> None:
        self._check()
        if self.fail_select_once:
            from curator.tv import TvError

            self.fail_select_once = False
            raise TvError("The TV did not answer the select")
        self.selected.append(content_id)

    async def change_matte(self, content_id: str, matte_id: str) -> None:
        self._check()
        self.mattes.append((content_id, matte_id))

    async def delete(self, content_ids: list[str]) -> None:
        self._check()
        if self.fail_delete:
            from curator.tv import TvError

            raise TvError("The TV refused the delete")
        self.deleted.extend(content_ids)
