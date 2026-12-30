# ABOUTME: Reads the Frame of Mind catalogue (catalog.json plus images) from a web address or a local folder.
# ABOUTME: Verifies checksums and refuses entries whose names could point outside the cache folder.
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

_LOGGER = logging.getLogger("docent.curator")

TIMEOUT = 120.0
ATTEMPTS = 3  # tries per web request; the catalogue host sometimes drops a connection
RETRY_PAUSE = 0.5  # seconds between tries
RETRYABLE_STATUS = (502, 503, 504)

# What catalogue entries must look like before any of their values names a file on disk, as in
# catalog/schema/artwork.schema.json. The catalogue host is not trusted to keep to that schema.
ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
FILE = re.compile(r"[a-z0-9-]+\.jpg")
SHA256 = re.compile(r"[0-9a-f]{64}")
JPEG = b"\xff\xd8"


class CatalogError(Exception):
    """The catalogue or an image could not be fetched."""


@dataclass(frozen=True)
class Artwork:
    """One published work."""

    data: dict[str, Any]

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def title(self) -> str:
        return self.data["title"]

    @property
    def artist(self) -> str:
        return self.data["artist"]["name"]

    @property
    def file(self) -> str:
        return self.data["image"]["file"]

    @property
    def sha256(self) -> str | None:
        return self.data["image"].get("sha256")

    def description(self, language: str = "en") -> str | None:
        texts = self.data.get("description") or {}
        return texts.get(language) or texts.get("en")

    @property
    def label(self) -> str:
        """Short label for menus."""
        return f"{self.title} — {self.artist}"


class CatalogSource:
    """Reads the catalogue from a web address or a local folder.

    The source holds ``catalog.json`` and an ``images/`` folder with one file per work.
    """

    def __init__(self, location: str) -> None:
        self._location = location.rstrip("/")
        self._local = not location.startswith(("http://", "https://"))

    async def _read(self, name: str) -> bytes:
        if self._local:
            path = Path(self._location) / name
            try:
                return await asyncio.to_thread(path.read_bytes)
            except OSError as err:
                raise CatalogError(f"cannot read {path}: {err}") from err
        url = f"{self._location}/{name}"
        for attempt in range(1, ATTEMPTS + 1):
            try:
                async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True) as http:
                    response = await http.get(url)
                    response.raise_for_status()
                    return response.content
            except httpx.HTTPError as err:
                transient = isinstance(err, httpx.TransportError) or (
                    isinstance(err, httpx.HTTPStatusError) and err.response.status_code in RETRYABLE_STATUS
                )
                if not transient or attempt == ATTEMPTS:
                    raise CatalogError(f"cannot fetch {url}: {err}") from err
                _LOGGER.warning("Fetching %s failed (attempt %d of %d): %s", url, attempt, ATTEMPTS, err)
                await asyncio.sleep(RETRY_PAUSE)
        raise AssertionError("unreachable")

    async def load(self, cache: Path | None = None) -> list[Artwork]:
        """Read the works. With ``cache``, a good ``catalog.json`` is kept there and used when the source fails."""
        fetched = True
        try:
            raw = await self._read("catalog.json")
        except CatalogError as err:
            if cache is None or not cache.exists():
                raise
            _LOGGER.warning("Using the cached catalogue index: %s", err)
            raw = await asyncio.to_thread(cache.read_bytes)
            fetched = False
        works = self._parse(raw)
        if fetched and cache is not None:
            await asyncio.to_thread(_write, cache, raw)
        return works

    def _parse(self, raw: bytes) -> list[Artwork]:
        try:
            data = json.loads(raw)
        except ValueError as err:
            raise CatalogError(f"catalog.json is not valid JSON: {err}") from err
        if not isinstance(data, dict):
            raise CatalogError("catalog.json is not a JSON object")
        if data.get("schema_version") != 1:
            raise CatalogError(f"unsupported catalogue version {data.get('schema_version')!r}")
        works = []
        for item in data.get("works") or []:
            problem = unsafe(item)
            if problem:
                _LOGGER.warning("Leaving out a catalogue entry: %s", problem)
                continue
            works.append(Artwork(item))
        if not works:
            raise CatalogError("the catalogue has no usable works")
        return works

    async def fetch_image(self, artwork: Artwork, target: Path) -> Path:
        """Download a work's image into ``target`` (a folder) and check it."""
        path = _inside(target, artwork.file)
        if path.exists() and artwork.sha256:
            current = await asyncio.to_thread(_sha256, path)
            if current == artwork.sha256:
                return path
        body = await self._read(f"images/{artwork.file}")
        if artwork.sha256 and hashlib.sha256(body).hexdigest() != artwork.sha256:
            raise CatalogError(_mismatch(f"images/{artwork.file}", body))
        if not body.startswith(JPEG):
            raise CatalogError(_mismatch(f"images/{artwork.file}", body))
        await asyncio.to_thread(_write, path, body)
        return path


def unsafe(entry: Any) -> str | None:
    """Why a catalogue entry cannot be used safely, or None when it can.

    Its id and file name become paths in the cache and its checksum part of a comparison, so they
    must match the schema's patterns: nothing in them can point outside the cache folder.
    """
    if not isinstance(entry, dict):
        return "not an object"
    work_id = entry.get("id")
    if not isinstance(work_id, str) or not ID.fullmatch(work_id):
        return f"id {work_id!r} is not a valid id"
    image = entry.get("image")
    if not isinstance(image, dict):
        return f"{work_id} has no image"
    file = image.get("file")
    if not isinstance(file, str) or not FILE.fullmatch(file):
        return f"{work_id} has an invalid image file name {file!r}"
    title = entry.get("title")
    if not isinstance(title, str) or not title:
        return f"{work_id} has no title"
    artist = entry.get("artist")
    name = artist.get("name") if isinstance(artist, dict) else None
    if not isinstance(name, str) or not name:
        return f"{work_id} has no artist name"
    for key in ("tags", "content", "colors"):
        if entry.get(key) is not None and not isinstance(entry[key], dict):
            return f"{work_id} has an invalid {key} section"
    digest = image.get("sha256")
    if digest is not None and not (isinstance(digest, str) and SHA256.fullmatch(digest)):
        return f"{work_id} has an invalid image checksum"
    return None


def _inside(folder: Path, name: str) -> Path:
    """``folder / name``, refused unless it stays inside ``folder``."""
    path = folder / name
    if path.resolve().parent != folder.resolve():
        raise CatalogError(f"refusing to write {name!r} outside {folder}")
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _write(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".part")
    temporary.write_bytes(body)
    temporary.replace(path)


def _mismatch(name: str, body: bytes) -> str:
    """Why a file failed its checksum: most often the host answered with a page instead of the image."""
    if not body.startswith(JPEG):
        return (
            f"{name} is not an image; the catalogue host answered with something else, often because that "
            "folder is not published there or a redirect sends it elsewhere"
        )
    return f"checksum mismatch for {name}"
