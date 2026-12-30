# ABOUTME: Holds the curator's configuration, settings and state and saves them as JSON in the data directory.
# ABOUTME: Writes atomically and backs up a corrupt file before starting again from defaults.
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from curator.matte import MATTE_COLORS, MATTE_STYLES
from curator.selection import SEASONS, SUBJECTS, WEATHER_TYPES, Palette, Preference, Selection, Settings

log = logging.getLogger("docent.curator")

DEFAULT_CATALOG_URL = "https://fjwillemsen.com/frame-of-mind"
DEFAULT_CHANGE_TIME = "07:00"

_CHANGE_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")  # HH:MM only; an offset or seconds would make the clock comparison fail

# Settings that must be true or false, and settings made of named entries.
_BOOLEANS = (
    "season_mode",
    "weather_mode",
    "allow_nudity",
    "allow_violence",
    "allow_religious",
    "allow_mythology",
    "occasion_nudity",
    "occasion_violence",
    "occasion_religious",
)
_TABLES = ("seasons", "weather", "occasions", "subjects")

# Settings for one choice only (an automation narrows a single pick); never stored.
_TRANSIENT = ("palette_only", "only_subjects")


@dataclass
class Config:
    """Where the TV owner lives and how the TV should look; changed through the API."""

    latitude: float | None = None
    longitude: float | None = None
    country: str | None = None  # ISO 3166 code; decides which occasions are on for a new install
    change_time: str = DEFAULT_CHANGE_TIME  # HH:MM, local time of the container
    catalog_url: str = DEFAULT_CATALOG_URL  # set with CURATOR_CATALOG_URL only; read at start-up
    freezing_c: float = 0.0
    hot_c: float = 25.0
    matte_style: str = "none"
    matte_color: str = "match_white"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Config:
        def number(name: str) -> float | None:
            raw = env.get(name, "").strip()
            return float(raw) if raw else None

        country = (env.get("CURATOR_COUNTRY") or "").strip().upper()
        return cls(
            latitude=number("CURATOR_LATITUDE"),
            longitude=number("CURATOR_LONGITUDE"),
            country=country or None,
            change_time=(env.get("CURATOR_CHANGE_TIME") or DEFAULT_CHANGE_TIME).strip(),
            catalog_url=(env.get("CURATOR_CATALOG_URL") or DEFAULT_CATALOG_URL).strip(),
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, base: Config) -> Config:
        known = {f.name for f in dataclasses.fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown config keys: {', '.join(sorted(unknown))}")
        if "catalog_url" in data and data["catalog_url"] != base.catalog_url:
            raise ValueError("catalog_url can only be set with CURATOR_CATALOG_URL")
        values = dataclasses.asdict(base) | dict(data)
        for name in ("latitude", "longitude", "freezing_c", "hot_c"):
            if values[name] is not None:
                try:
                    values[name] = float(values[name])
                except (ValueError, TypeError) as err:
                    raise ValueError(f"{name} must be a number") from err
        if values["country"]:
            values["country"] = str(values["country"]).upper()
        return cls(**values)

    def validate(self) -> None:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude go together")
        if self.latitude is not None and not -90 <= self.latitude <= 90:
            raise ValueError("latitude must be between -90 and 90")
        if self.longitude is not None and not -180 <= self.longitude <= 180:
            raise ValueError("longitude must be between -180 and 180")
        if not isinstance(self.change_time, str) or not _CHANGE_TIME.fullmatch(self.change_time):
            raise ValueError("change_time must look like 07:00")
        if not isinstance(self.matte_style, str) or self.matte_style not in MATTE_STYLES:
            raise ValueError(f"matte_style must be one of {', '.join(MATTE_STYLES)}")
        if not isinstance(self.matte_color, str) or self.matte_color not in MATTE_COLORS:
            raise ValueError(f"matte_color must be one of {', '.join(MATTE_COLORS)}")


@dataclass
class State:
    """What the curator remembers between restarts."""

    current: str | None = None
    shown_on: str | None = None  # ISO date of the last change
    shown_at: str | None = None  # ISO date and time of the last change
    manual: bool = False
    reason: str | None = None
    forecast: list[str] = field(default_factory=list)
    rotation: bool = True  # False pauses the daily change
    history: dict[str, str] = field(default_factory=dict)  # id -> ISO date last shown, oldest first
    uploads: dict[str, str] = field(default_factory=dict)  # catalogue id -> TV content id, oldest first
    mattes: dict[str, str] = field(default_factory=dict)  # catalogue id -> matte id the TV has for that upload
    hidden: list[str] = field(default_factory=list)
    forgotten: list[str] = field(default_factory=list)  # shown works the repeat window ignores
    queued: str | None = None  # chosen by hand to be shown at the next change
    favorites: list[str] = field(default_factory=list)  # starred by the user; treated as tier S
    unfavorites: list[str] = field(default_factory=list)  # tier S works the user unstarred; treated as tier A
    last_error: str | None = None


def settings_to_dict(settings: Settings) -> dict[str, Any]:
    data = dataclasses.asdict(settings)
    for name in _TRANSIENT:
        data.pop(name)
    return json.loads(json.dumps(data))  # enums become their plain string values


def settings_from_dict(data: Mapping[str, Any]) -> Settings:
    """Build settings from stored or submitted values; missing keys keep their defaults."""
    base = Settings()
    known = {f.name for f in dataclasses.fields(Settings)} - set(_TRANSIENT)
    changes: dict[str, Any] = {}
    for name in known & set(data):
        value = data[name]
        if name in _TABLES and not isinstance(value, dict):
            raise ValueError(f"{name} must be an object")
        if name in _BOOLEANS and not isinstance(value, bool):
            raise ValueError(f"{name} must be true or false")
        if name == "repeat_days" and (not isinstance(value, int) or isinstance(value, bool) or value < 1):
            raise ValueError("repeat_days must be a whole number of at least 1")
        if name in ("seasons", "weather"):
            keys = SEASONS if name == "seasons" else WEATHER_TYPES
            current = getattr(base, name)
            changes[name] = {key: Preference(value.get(key, current[key])) for key in keys}
        elif name == "occasions":
            changes[name] = {key: bool(value.get(key, False)) for key in base.occasions}
        elif name == "subjects":
            changes[name] = {key: bool(value.get(key, True)) for key in SUBJECTS}
        elif name == "selection":
            changes[name] = Selection(value)
        elif name == "palette":
            changes[name] = Palette(value)
        else:
            changes[name] = value
    return dataclasses.replace(base, **changes)


def _read(path: Path) -> dict[str, Any] | None:
    """The JSON object in ``path``; None when it is missing, or corrupt (after backing it up)."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        return data
    except ValueError as err:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
        backup = path.with_suffix(f".corrupt.{stamp}")
        try:
            backup.write_bytes(path.read_bytes())
        except OSError:
            pass
        log.error("Corrupt JSON in %s, backed up to %s and starting from defaults: %s", path.name, backup.name, err)
        return None


def _write(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True))
    temporary.replace(path)


class Store:
    """The curator's two JSON files."""

    def __init__(self, data_dir: Path) -> None:
        self.settings_file = data_dir / "curator_settings.json"
        self.state_file = data_dir / "curator_state.json"

    def load_settings(self) -> tuple[Config, Settings]:
        base = Config.from_env()
        defaults = Settings(occasions=Settings.occasion_defaults(base.country))
        raw = _read(self.settings_file)
        if raw is None:
            if not _CHANGE_TIME.fullmatch(base.change_time):
                log.error("Ignoring CURATOR_CHANGE_TIME %r, it must look like 07:00", base.change_time)
                base = dataclasses.replace(base, change_time=DEFAULT_CHANGE_TIME)
            return base, defaults
        try:
            # The environment decides the catalogue; whatever an older settings file saved is ignored.
            saved = {key: value for key, value in (raw.get("config") or {}).items() if key != "catalog_url"}
            config = Config.from_dict(saved, base=base)
            config.validate()
            rules = raw.get("rules")
            settings = settings_from_dict(rules) if rules is not None else defaults
        except (ValueError, TypeError, AttributeError) as err:
            log.error("Ignoring the stored curator settings: %s", err)
            return base, defaults
        return config, settings

    def save_settings(self, config: Config, settings: Settings) -> None:
        _write(self.settings_file, {"config": dataclasses.asdict(config), "rules": settings_to_dict(settings)})

    def load_state(self) -> State:
        raw = _read(self.state_file) or {}
        known = {f.name for f in dataclasses.fields(State)}
        return State(**{key: value for key, value in raw.items() if key in known})

    def save_state(self, state: State) -> None:
        _write(self.state_file, dataclasses.asdict(state))
