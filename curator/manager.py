# ABOUTME: Runs the daily art change: picks a work by the selection rules, puts it on the TV and remembers it.
# ABOUTME: The TV, forecast and clock are passed in, so tests and server.py each supply their own.
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import logging
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from curator.catalog import Artwork, CatalogError, CatalogSource
from curator.matte import matte_id
from curator.selection import (
    Work,
    candidates,
    choose,
    everyday_count,
    season_for,
)
from curator.store import Config, Store, settings_from_dict, settings_to_dict
from curator.tv import Tv, TvError
from curator.weather import WeatherError

log = logging.getLogger("docent.curator")

TV_KEEP = 8  # how many of our own uploads to keep on the TV
CACHE_KEEP = 24  # how many catalogue images to keep on disk

ForecastFn = Callable[[Config], Awaitable[Mapping[dt.date, frozenset[str]]]]


class CuratorError(Exception):
    """Something the caller should hear about; ``status`` is the HTTP status the API answers with."""

    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.status = status


class Curator:
    """Owns the catalogue, the settings and the state, and shows works on the TV."""

    def __init__(
        self,
        *,
        data_dir: Path,
        tv: Tv,
        forecast: ForecastFn,
        now: Callable[[], dt.datetime],
        make_source: Callable[[str], CatalogSource] = CatalogSource,
    ) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self.store = Store(data_dir)
        self.config, self.settings = self.store.load_settings()
        self.state = self.store.load_state()
        self.works: dict[str, Artwork] = {}
        self._tv = tv
        self._forecast_fn = forecast
        self._now = now
        self._source = make_source(self.config.catalog_url)
        self._cache = data_dir / "catalog"
        self._lock = asyncio.Lock()

    # ----- catalogue -----------------------------------------------------------

    async def refresh_catalog(self) -> None:
        try:
            works = await self._source.load(cache=self._cache / "catalog.json")
        except CatalogError as err:
            raise CuratorError(f"The catalogue could not be loaded: {err}", status=503) from err
        async with self._lock:
            self.works = {work.id: work for work in works}

    def catalog_list(self) -> list[dict[str, Any]]:
        return sorted(
            ({"id": w.id, "title": w.title, "artist": w.artist, "tier": self.tier(w.id)} for w in self.works.values()),
            key=lambda item: item["title"],
        )

    # ----- tiers and favourites ----------------------------------------------------

    def is_favorite(self, artwork_id: str) -> bool:
        if artwork_id in self.state.favorites:
            return True
        work = self.works.get(artwork_id)
        return bool(work and work.data.get("tier") == "s" and artwork_id not in self.state.unfavorites)

    def tier(self, artwork_id: str) -> str:
        """A favourite counts as tier S; a catalogue tier S work the user unstarred counts as A."""
        if self.is_favorite(artwork_id):
            return "s"
        catalogue_tier = self.works[artwork_id].data.get("tier", "a")
        return "a" if catalogue_tier == "s" else catalogue_tier

    async def set_favorite(self, artwork_id: str, favorite: bool) -> None:
        work = self._work_or_404(artwork_id)
        in_catalogue_s = work.data.get("tier") == "s"
        if favorite:
            if artwork_id in self.state.unfavorites:
                self.state.unfavorites.remove(artwork_id)
            if not in_catalogue_s and artwork_id not in self.state.favorites:
                self.state.favorites.append(artwork_id)
        else:
            if artwork_id in self.state.favorites:
                self.state.favorites.remove(artwork_id)
            if in_catalogue_s and artwork_id not in self.state.unfavorites:
                self.state.unfavorites.append(artwork_id)
        self._save_state()

    # ----- choosing -----------------------------------------------------------

    def _selection_work(self, artwork: Artwork) -> Work:
        """The selection rules' view of a work, with the user's favourites applied."""
        work = Work.from_catalog(artwork.data)
        tier = self.tier(artwork.id)
        return work if tier == work.tier else dataclasses.replace(work, tier=tier)

    def _rules(self, forecast: frozenset[str]) -> dict[str, Any]:
        """The arguments the selection rules need, as things stand now."""
        today = self._now().date()
        exclude = set(self.state.hidden)
        if self.state.current:
            exclude.add(self.state.current)
        return {
            "works": [self._selection_work(w) for w in self.works.values()],
            "settings": self.settings,
            "today": today,
            "season": season_for(today, southern=(self.config.latitude or 0) < 0),
            "forecast": forecast,
            "history": {
                key: dt.date.fromisoformat(value)
                for key, value in self.state.history.items()
                if key not in self.state.forgotten
            },
            "exclude": exclude,
            "country": self.config.country,
        }

    async def _forecast(self) -> frozenset[str]:
        """Today's weather types, or none when weather mode is off, there is no location or the fetch fails."""
        if not self.settings.weather_mode or self.config.latitude is None or self.config.longitude is None:
            return frozenset()
        try:
            days = await self._forecast_fn(self.config)
        except WeatherError as err:
            log.warning("No forecast, choosing without the weather: %s", err)
            return frozenset()
        return days.get(self._now().date(), frozenset())

    async def candidates_view(self) -> dict[str, Any]:
        """The works the next change would choose from, most likely first, with the rules that shaped the pool."""
        rules = self._rules(await self._forecast())
        pool = candidates(**rules)
        everyday = everyday_count(rules["works"], self.settings, self.state.hidden)
        if pool is None:
            return {"count": 0, "everyday_works": everyday, "reasons": [], "works": []}
        chances = pool.chances()
        works = sorted(
            (
                {
                    "id": w.id,
                    "title": self.works[w.id].title,
                    "artist": self.works[w.id].artist,
                    "chance": round(chances[w.id] * 100, 1),
                }
                for w in pool.works
            ),
            key=lambda item: -item["chance"],
        )
        return {"count": len(works), "everyday_works": everyday, "reasons": pool.reasons, "works": works}

    async def next(self) -> dict[str, Any]:
        """Choose a work by the rules (or the one queued in advance), show it and return it."""
        if not self.works:
            await self.refresh_catalog()
        forecast = await self._forecast()  # before the lock, so a slow weather service blocks nobody
        async with self._lock:
            queued = self.state.queued
            if queued in self.works and queued not in self.state.hidden:
                artwork, reason = self.works[queued], "chosen in advance"
            else:
                choice = choose(**self._rules(forecast))
                if choice is None:
                    raise CuratorError("No artwork is allowed by the current settings", status=409)
                artwork, reason = self.works[choice.id], choice.reason
            await self._show_locked(artwork, manual=False, reason=reason)
            self.state.forecast = sorted(forecast)
            self._save_state()
            return {**self._summary(artwork), "reason": reason}

    async def daily_change(self) -> None:
        """What the scheduler runs: refresh the catalogue, then change the work unless the rotation is paused."""
        if not self.state.rotation:
            return
        try:
            await self.refresh_catalog()
        except CuratorError as err:
            log.warning("Keeping the catalogue we have: %s", err)
        try:
            await self.next()
        except CuratorError as err:
            self.state.last_error = str(err)
            self._save_state()
            raise

    # ----- showing --------------------------------------------------------------

    async def show(self, artwork_id: str, *, manual: bool = True, reason: str | None = None) -> None:
        artwork = self._work_or_404(artwork_id)
        async with self._lock:
            await self._show_locked(artwork, manual=manual, reason=reason)

    async def _show_locked(self, artwork: Artwork, *, manual: bool, reason: str | None) -> None:
        """Show a work and record it. The caller holds ``self._lock``."""
        artwork_id = artwork.id
        if not manual and artwork_id in self.state.hidden:
            raise CuratorError(f"{artwork.title} is hidden", status=409)
        try:
            await self._display(artwork)
        except (TvError, CatalogError, OSError) as err:
            self.state.last_error = str(err)
            self._save_state()
            log.warning("Could not show %s: %s", artwork.id, err)
            raise CuratorError(f"Could not show {artwork.title}: {err}") from err
        today = self._now().date().isoformat()
        self.state.current = artwork_id
        self.state.shown_on = today
        self.state.shown_at = self._now().isoformat()
        self.state.manual = manual
        self.state.reason = "chosen by hand" if manual else reason
        # Keep the history in the order works were shown, so works shown on the same day stay in order.
        self.state.history.pop(artwork_id, None)
        self.state.history[artwork_id] = today
        if artwork_id in self.state.forgotten:
            self.state.forgotten.remove(artwork_id)
        if self.state.queued == artwork_id:
            self.state.queued = None
        self.state.last_error = None
        self._save_state()

    def changed_since(self, moment: dt.datetime) -> bool:
        """True when a work was shown after ``moment``."""
        return self.state.shown_at is not None and dt.datetime.fromisoformat(self.state.shown_at) > moment

    def catch_up_due(self) -> bool:
        """True when the rotation is on, today's change time has passed and nothing was shown today."""
        now = self._now()
        if not self.state.rotation or now.time() < self.change_time():
            return False
        return self.state.shown_at is None or dt.datetime.fromisoformat(self.state.shown_at).date() != now.date()

    def _matte(self, artwork: Artwork) -> str:
        return matte_id(self.config.matte_style, self.config.matte_color, artwork.data.get("colors"))

    async def _display(self, artwork: Artwork) -> None:
        matte = self._matte(artwork)
        content_id = self.state.uploads.get(artwork.id)
        old: tuple[str, str | None] | None = None
        if content_id:
            try:
                # The matte first: the TV redraws the frame only when the work is selected (again).
                if self.state.mattes.get(artwork.id, "none") != matte:
                    await self._tv.change_matte(content_id, matte)
                    self.state.mattes[artwork.id] = matte
                await self._tv.select(content_id)
                self.state.uploads[artwork.id] = self.state.uploads.pop(artwork.id)  # newest last
                return
            except TvError as err:
                # Most likely gone from the TV, so upload it again. If the TV is only unreachable the
                # upload fails too, and the record is restored so the old copy is not forgotten.
                log.info("Could not show the TV's copy of %s (%s); uploading it again", artwork.id, err)
                old = (self.state.uploads.pop(artwork.id), self.state.mattes.pop(artwork.id, None))
        try:
            path = await self._source.fetch_image(artwork, self._cache / "images")
            image = await asyncio.to_thread(path.read_bytes)
            new_id = await self._tv.upload(image, matte)
        except BaseException:
            if old:
                self.state.uploads[artwork.id] = old[0]
                if old[1] is not None:
                    self.state.mattes[artwork.id] = old[1]
            raise
        self.state.uploads[artwork.id] = new_id
        self.state.mattes[artwork.id] = matte
        self._save_state()
        if old:
            try:
                await self._tv.delete([old[0]])
            except TvError as err:
                log.debug("Could not delete the old copy %s of %s from the TV: %s", old[0], artwork.id, err)
        await self._tv.select(new_id)
        try:
            await self._tidy(keep=artwork)
        except Exception:
            log.exception("Cleanup after showing %s failed", artwork.id)

    async def _tidy(self, *, keep: Artwork) -> None:
        """Remove our older uploads from the TV and older images from the cache. Never touches other pictures."""
        while len(self.state.uploads) > TV_KEEP:
            old_id = next(iter(self.state.uploads))
            if old_id == keep.id:
                break
            content_id = self.state.uploads[old_id]
            try:
                await self._tv.delete([content_id])
            except TvError as err:
                # Keep the record, so the next tidy tries this copy again.
                log.warning("Could not delete %s from the TV: %s", content_id, err)
                break
            self.state.uploads.pop(old_id)
            self.state.mattes.pop(old_id, None)
        await asyncio.to_thread(_prune_cache, self._cache / "images", CACHE_KEEP, keep.file)

    # ----- hiding, queueing, pausing --------------------------------------------

    async def hide(self, artwork_id: str) -> None:
        """Leave a work out from now on; when it is on screen, move on to another."""
        self._work_or_404(artwork_id)
        # Wait for a change in progress, so the work is not put on screen after it was hidden.
        async with self._lock:
            if artwork_id not in self.state.hidden:
                self.state.hidden.append(artwork_id)
            for starred in (self.state.favorites, self.state.unfavorites):
                if artwork_id in starred:
                    starred.remove(artwork_id)
            if self.state.queued == artwork_id:
                self.state.queued = None
            self._save_state()
            on_screen = self.state.current == artwork_id
        if on_screen:
            try:
                await self.next()
            except CuratorError as err:
                # The hide itself worked; the failure to move on is reported through the status.
                self.state.last_error = str(err)
                self._save_state()

    async def unhide(self, artwork_id: str | None = None) -> None:
        """Allow one hidden work again, or all of them."""
        if artwork_id is None:
            self.state.hidden.clear()
        elif artwork_id in self.state.hidden:
            self.state.hidden.remove(artwork_id)
        self._save_state()

    async def set_queued(self, artwork_id: str | None) -> None:
        """Choose the work the next change shows, instead of choosing by the rules."""
        if artwork_id is not None:
            self._work_or_404(artwork_id)
        self.state.queued = artwork_id
        self._save_state()

    async def set_rotation(self, on: bool) -> None:
        self.state.rotation = on
        self._save_state()

    # ----- settings ------------------------------------------------------------

    def change_time(self) -> dt.time:
        return dt.time.fromisoformat(self.config.change_time)

    def settings_view(self) -> dict[str, Any]:
        return {"config": dataclasses.asdict(self.config), "rules": settings_to_dict(self.settings)}

    async def update_settings(
        self, *, config: Mapping[str, Any] | None = None, rules: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Apply changes to the config and the rules together, or none of them (``ValueError``).

        ``catalog_url`` cannot be changed here; it comes from ``CURATOR_CATALOG_URL``.
        """
        new_config = Config.from_dict(config or {}, base=self.config)
        new_config.validate()
        merged = settings_to_dict(self.settings)
        unknown = set(rules or {}) - set(merged)
        if unknown:
            raise ValueError(f"unknown settings: {', '.join(sorted(unknown))}")
        for key, value in (rules or {}).items():
            merged[key] = {**merged[key], **value} if isinstance(merged[key], dict) and isinstance(value, dict) else value
        try:
            new_settings = settings_from_dict(merged)
        except (TypeError, AttributeError) as err:
            raise ValueError(f"invalid settings: {err}") from err
        self.store.save_settings(new_config, new_settings)
        self.config, self.settings = new_config, new_settings
        return self.settings_view()

    # ----- status -----------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        location_set = self.config.latitude is not None and self.config.longitude is not None
        current = self.works.get(self.state.current) if self.state.current else None
        return {
            "current": self._summary(current) if current else None,
            "favorite": bool(current and self.is_favorite(current.id)),
            "reason": self.state.reason,
            "shown_on": self.state.shown_on,
            "manual": self.state.manual,
            "rotation": self.state.rotation,
            "queued": self.state.queued,
            "hidden": list(self.state.hidden),
            "forecast": list(self.state.forecast),
            "last_error": self.state.last_error,
            "catalogue_size": len(self.works),
            "change_time": self.config.change_time,
            "location_set": location_set,
            "weather_active": self.settings.weather_mode and location_set,
        }

    # ----- helpers -----------------------------------------------------------------

    def _work_or_404(self, artwork_id: str) -> Artwork:
        artwork = self.works.get(artwork_id)
        if artwork is None:
            raise CuratorError(f"Unknown artwork {artwork_id}", status=404)
        return artwork

    def _summary(self, artwork: Artwork) -> dict[str, Any]:
        return {
            "id": artwork.id,
            "title": artwork.title,
            "artist": artwork.artist,
            "description": artwork.description(),
        }

    def _save_state(self) -> None:
        self.store.save_state(self.state)


def _prune_cache(folder: Path, keep: int, current: str | None) -> None:
    """Delete all but the ``keep`` newest images in ``folder``, and never the one on screen."""
    files = sorted(folder.glob("*.jpg"), key=lambda path: path.stat().st_mtime, reverse=True)
    for path in files[keep:]:
        if path.name != current:
            path.unlink(missing_ok=True)
