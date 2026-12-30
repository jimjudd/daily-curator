# ABOUTME: Chooses the day's artwork from the catalogue by season, weather, occasion, taste and history.
# ABOUTME: Pure Python with no framework imports, so the rules can be tested on their own.
"""Choosing the day's artwork.

This module has no Home Assistant imports so it can be tested on its own.
The rules are described in docs/architecture.md.
"""

from __future__ import annotations

import datetime as dt
import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

SEASONS = ("spring", "summer", "autumn", "winter")
WEATHER_TYPES = (
    "sunny",
    "calm",
    "wind",
    "storm",
    "rain",
    "fog",
    "snow",
    "freezing",
    "hot",
    "clear_night",
)

# A work tagged with the key is left out when the forecast holds any of the values.
CONFLICTS: dict[str, frozenset[str]] = {
    "snow": frozenset({"hot"}),
    "freezing": frozenset({"hot"}),
    "hot": frozenset({"freezing", "snow"}),
    "calm": frozenset({"storm"}),
    "storm": frozenset({"calm"}),
}

# Subjects a work can have; each can be switched off.
SUBJECTS = ("nature", "cityscape", "still_life", "people")

# Tiers of the catalogue: S holds the top picks and favourites, A the core selection; B and C are
# chosen less often.
TIER_WEIGHT: dict[str, float] = {"s": 2.0, "a": 1.0, "b": 0.5, "c": 0.25}


class Selection(StrEnum):
    """How much of the catalogue takes part."""

    CURATED = "curated"  # tiers S and A
    BROAD = "broad"  # tiers S, A and B
    EVERYTHING = "everything"  # every tier


SELECTION_TIERS: dict[Selection, frozenset[str]] = {
    Selection.CURATED: frozenset({"s", "a"}),
    Selection.BROAD: frozenset({"s", "a", "b"}),
    Selection.EVERYTHING: frozenset({"s", "a", "b", "c"}),
}


class Palette(StrEnum):
    """A preferred mood of colour; matching works are chosen more often, none are left out."""

    ANY = "any"
    WARM = "warm"
    COOL = "cool"
    LIGHT = "light"
    DARK = "dark"


PALETTE_WEIGHT = 3.0  # how much more likely a work in the preferred palette is
# Which measure each palette uses, the share of the catalogue that counts as a match, and whether high
# values match. Truly dark pictures are rarer than light ones, so dark takes a smaller share.
PALETTE_RULES: dict[str, tuple[str, float, bool]] = {
    "warm": ("warmth", 0.25, True),
    "cool": ("warmth", 0.25, False),
    "light": ("shadows", 0.25, True),
    "dark": ("key", 0.15, False),
}

# Occasions, with the countries (ISO 3166 codes) whose installations have them on by default.
# None: on by default everywhere.
OCCASIONS: dict[str, frozenset[str] | None] = {
    "christmas": None,
    "new_years_eve": None,
    "easter": frozenset(),  # off by default everywhere
    "kings_day": frozenset({"NL"}),
    "independence_day": frozenset({"US"}),
    "bastille_day": frozenset({"FR"}),
    "armistice_day": frozenset({"AU", "BE", "CA", "FR", "GB", "NZ"}),
    "ww2_remembrance": frozenset({"BE", "FR", "GB", "NL"}),
}

MIN_WORKS = 20  # fewer works than this, or than days in the repeat window, earns a warning
MATCH_WEIGHT = 5.0  # how much more likely a work is when its weather matches the forecast


class Preference(StrEnum):
    """How a season or weather type takes part in the choice."""

    AUTO = "auto"
    ALWAYS = "always"
    NEVER = "never"


@dataclass(frozen=True)
class Work:
    """The parts of a catalogue entry that the choice depends on."""

    id: str
    seasons: frozenset[str] = frozenset()
    weather: frozenset[str] = frozenset()
    nudity: bool = False
    violence: bool = False
    religious: bool = False
    mythology: bool = False
    topical: bool = False  # only shown when its weather is forecast
    occasions: frozenset[str] = frozenset()  # only shown on these occasions
    subjects: frozenset[str] = frozenset()
    tier: str = "a"
    warmth: float | None = None  # -1 cool to 1 warm
    key: float | None = None  # perceived lightness, 0 dark to 1 light
    shadows: float | None = None  # lightness of the darkest tenth, 0 to 1

    @classmethod
    def from_catalog(cls, entry: Mapping) -> Work:
        tags = entry.get("tags", {})
        content = entry.get("content", {})
        return cls(
            id=entry["id"],
            seasons=frozenset(tags.get("seasons", ())),
            weather=frozenset(tags.get("weather", ())),
            nudity=bool(content.get("nudity")),
            violence=bool(content.get("violence")),
            religious=bool(content.get("religious")),
            mythology=bool(content.get("mythology")),
            topical=bool(tags.get("topical")),
            occasions=frozenset(tags.get("occasions", ())),
            subjects=frozenset(tags.get("subjects", ())),
            tier=entry.get("tier", "a"),
            warmth=(entry.get("colors") or {}).get("warmth"),
            key=(entry.get("colors") or {}).get("key"),
            shadows=(entry.get("colors") or {}).get("shadows"),
        )


@dataclass
class Settings:
    """User settings that shape the choice."""

    season_mode: bool = True
    weather_mode: bool = True
    seasons: dict[str, Preference] = field(default_factory=lambda: dict.fromkeys(SEASONS, Preference.AUTO))
    weather: dict[str, Preference] = field(default_factory=lambda: dict.fromkeys(WEATHER_TYPES, Preference.AUTO))
    repeat_days: int = 60
    allow_nudity: bool = False
    allow_violence: bool = False
    allow_religious: bool = False
    allow_mythology: bool = True
    occasions: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(OCCASIONS, False))
    occasion_nudity: bool = False  # allow nudity in occasion works on their day
    occasion_violence: bool = False
    occasion_religious: bool = True  # a nativity at Christmas, even with religious works off
    selection: Selection = Selection.BROAD
    palette: Palette = Palette.ANY
    subjects: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(SUBJECTS, True))
    # For one choice from an automation, not stored: only works in the palette, and only these subjects.
    palette_only: bool = False
    only_subjects: frozenset[str] | None = None

    @classmethod
    def occasion_defaults(cls, country: str | None) -> dict[str, bool]:
        """Which occasions are on for a new installation in this country."""
        return {name: homes is None or country in homes for name, homes in OCCASIONS.items()}


@dataclass(frozen=True)
class Choice:
    """The chosen work and why it was chosen."""

    id: str
    reason: str
    pool_size: int


def easter_sunday(year: int) -> dt.date:
    """Easter Sunday in the Gregorian calendar (the anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    wd = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 19 * wd) // 433
    month = (h + wd - 7 * m + 90) // 25
    return dt.date(year, month, (h + wd - 7 * m + 33 * month + 19) % 32)


def occasions_on(day: dt.date, country: str | None = None) -> frozenset[str]:
    """Return the occasions that fall on a date, in a country where the date depends on it."""
    found = set()
    # Easter runs from Good Friday to Easter Monday.
    if -2 <= (day - easter_sunday(day.year)).days <= 1:
        found.add("easter")
    if day.month == 12 and 24 <= day.day <= 26:
        found.add("christmas")
    if day.month == 12 and day.day == 31:
        found.add("new_years_eve")
    # King's Day is on 27 April, or on the 26th when the 27th is a Sunday.
    kings_day = dt.date(day.year, 4, 27)
    if kings_day.weekday() == 6:
        kings_day = dt.date(day.year, 4, 26)
    if day == kings_day:
        found.add("kings_day")
    if day.month == 7 and day.day == 4:
        found.add("independence_day")
    if day.month == 7 and day.day == 14:
        found.add("bastille_day")
    if day.month == 11 and day.day == 11:
        found.add("armistice_day")
    # The Netherlands remembers on 4 May and celebrates liberation on 5 May; elsewhere VE Day, 8 May.
    ww2_days = (4, 5) if country == "NL" else (8,)
    if day.month == 5 and day.day in ww2_days:
        found.add("ww2_remembrance")
    return frozenset(found)


def season_for(day: dt.date, southern: bool = False) -> str:
    """Return the meteorological season for a date."""
    index = (day.month % 12) // 3  # Dec-Feb 0, Mar-May 1, Jun-Aug 2, Sep-Nov 3
    if southern:
        index = (index + 2) % 4
    return ("winter", "spring", "summer", "autumn")[index]


@dataclass
class Pool:
    """The works the next choice is drawn from, each with its relative weight."""

    works: list[Work]
    weights: list[float]
    reasons: list[str]

    def chances(self) -> dict[str, float]:
        """The chance of each work being chosen, from 0 to 1."""
        total = sum(self.weights)
        return {w.id: weight / total for w, weight in zip(self.works, self.weights, strict=True)}


def palette_matches(works: Iterable[Work], palette: Palette) -> frozenset[str]:
    """Ids of the works in the preferred palette: the warmest, coolest, lightest or darkest share of the given works."""
    if Palette(palette) is Palette.ANY:
        return frozenset()
    measure, share, high = PALETTE_RULES[Palette(palette).value]
    scored = [(getattr(w, measure), w.id) for w in works if getattr(w, measure) is not None]
    if not scored:
        return frozenset()
    scored.sort(reverse=high)
    cutoff = scored[max(1, round(len(scored) * share)) - 1][0]
    return frozenset(i for v, i in scored if (v >= cutoff if high else v <= cutoff))


def _permitted(works: Iterable[Work], settings: Settings, excluded: set[str]) -> list[Work]:
    """Works the settings allow on some day: not hidden, Never, outside the selection or a hidden subject."""
    never_seasons = {s for s, p in settings.seasons.items() if p is Preference.NEVER}
    never_weather = {w for w, p in settings.weather.items() if p is Preference.NEVER}
    tiers = SELECTION_TIERS[Selection(settings.selection)]
    hidden_subjects = {s for s, on in settings.subjects.items() if not on}
    only = settings.only_subjects
    return [
        w
        for w in works
        if w.id not in excluded
        and not (w.seasons & never_seasons)
        and not (w.weather & never_weather)
        and w.tier in tiers
        and (w.subjects & only if only is not None else not (w.subjects & hidden_subjects))
    ]


def _content_ok(work: Work, settings: Settings) -> bool:
    """Whether the content switches allow a work on an ordinary day."""
    return (
        (settings.allow_nudity or not work.nudity)
        and (settings.allow_violence or not work.violence)
        and (settings.allow_religious or not work.religious)
        and (settings.allow_mythology or not work.mythology)
    )


def everyday_count(works: Iterable[Work], settings: Settings, exclude: Iterable[str] = ()) -> int:
    """How many works the settings allow on ordinary days, whatever the season, weather or history."""
    return sum(1 for w in _permitted(works, settings, set(exclude)) if not w.occasions and _content_ok(w, settings))


def too_few_works(count: int, settings: Settings) -> bool:
    """Whether the settings leave so few works that they would come back within the repeat window."""
    return count < max(settings.repeat_days, MIN_WORKS)


def candidates(
    works: Iterable[Work],
    settings: Settings,
    *,
    today: dt.date,
    season: str,
    forecast: frozenset[str] = frozenset(),
    history: Mapping[str, dt.date] | None = None,
    exclude: Iterable[str] = (),
    country: str | None = None,
) -> Pool | None:
    """Return the works a choice would be drawn from, or None when no work is allowed at all.

    ``history`` maps work ids to the date each was last shown. ``exclude``
    holds ids that must not be chosen (the work on screen now, works the
    user has hidden).
    """
    history = history or {}
    excluded = set(exclude)
    works = list(works)
    in_palette = palette_matches(works, settings.palette)

    def weight(w: Work) -> float:
        return TIER_WEIGHT.get(w.tier, 1.0) * (PALETTE_WEIGHT if w.id in in_palette else 1.0)

    never_seasons = {s for s, p in settings.seasons.items() if p is Preference.NEVER}
    never_weather = {w for w, p in settings.weather.items() if p is Preference.NEVER}

    # 1. Never always wins, and so do the content rules.
    base = _permitted(works, settings, excluded)
    if settings.palette_only and Palette(settings.palette) is not Palette.ANY:
        base = [w for w in base if w.id in in_palette]
        if not base:
            return None

    # 2. On an occasion, its works take over. Their day may relax the content rules, and
    #    the season narrows them when it can.
    today_occasions = {o for o in occasions_on(today, country) if settings.occasions.get(o)}
    if today_occasions:
        festive = [
            w
            for w in base
            if w.occasions & today_occasions
            and (settings.allow_nudity or settings.occasion_nudity or not w.nudity)
            and (settings.allow_violence or settings.occasion_violence or not w.violence)
            and (settings.allow_religious or settings.occasion_religious or not w.religious)
            and (settings.allow_mythology or not w.mythology)
        ]
        # The season still counts: a snowy Christmas stays out of a southern summer,
        # unless no work for the occasion fits the season.
        if festive and settings.season_mode:
            wanted = ({season} | {s for s, p in settings.seasons.items() if p is Preference.ALWAYS}) - never_seasons
            festive = [w for w in festive if not w.seasons or w.seasons & wanted] or festive
        if festive:
            names = sorted({o for w in festive for o in w.occasions & today_occasions})
            weights = [weight(w) for w in festive]
            return _unrepeated(festive, weights, names, history, today, settings.repeat_days)

    allowed = [w for w in base if _content_ok(w, settings)]
    if not allowed:
        return None
    # Occasion works stay out on other days.
    ordinary = [w for w in allowed if not w.occasions]
    if ordinary:
        allowed = ordinary

    reasons: list[str] = []

    # 3. Season sets the pool.
    pool = allowed
    if settings.season_mode:
        wanted = {season} | {s for s, p in settings.seasons.items() if p is Preference.ALWAYS}
        wanted -= never_seasons
        in_season = [w for w in allowed if not w.seasons or w.seasons & wanted]
        if in_season:
            pool = in_season
            reasons.append(season)

    # 4. Weather adjusts the odds and leaves out contradictions. Topical works
    #    (a rainy street, a thunderstorm) only appear when their weather is forecast.
    active: set[str] = set()
    if settings.weather_mode:
        active = (set(forecast) | {t for t, p in settings.weather.items() if p is Preference.ALWAYS}) - never_weather
        untopical = [w for w in pool if not w.topical or w.weather & active]
        if untopical:
            pool = untopical
        if active:
            fitting = [w for w in pool if not any(CONFLICTS.get(tag, frozenset()) & active for tag in w.weather)]
            if fitting:
                pool = fitting
    # B and C works are chosen less often; a work in the preferred palette or matching the forecast more often.
    weights = [weight(w) * (MATCH_WEIGHT if w.weather & active else 1.0) for w in pool]

    return _unrepeated(pool, weights, reasons, history, today, settings.repeat_days)


def _unrepeated(
    pool: list[Work],
    weights: list[float],
    reasons: list[str],
    history: Mapping[str, dt.date],
    today: dt.date,
    repeat_days: int,
) -> Pool:
    """5. No repeats within the window; fall back to the least recently shown."""
    cutoff = today - dt.timedelta(days=repeat_days)
    fresh = [i for i, w in enumerate(pool) if history.get(w.id, dt.date.min) <= cutoff]
    if fresh:
        chosen_from = [pool[i] for i in fresh]
        weights = [weights[i] for i in fresh]
    else:
        oldest = min(history.get(w.id, dt.date.min) for w in pool)
        indices = [i for i, w in enumerate(pool) if history.get(w.id, dt.date.min) == oldest]
        chosen_from = [pool[i] for i in indices]
        weights = [weights[i] for i in indices]
    return Pool(works=chosen_from, weights=weights, reasons=reasons)


def choose(
    works: Iterable[Work],
    settings: Settings,
    *,
    today: dt.date,
    season: str,
    forecast: frozenset[str] = frozenset(),
    history: Mapping[str, dt.date] | None = None,
    exclude: Iterable[str] = (),
    country: str | None = None,
    rng: random.Random | None = None,
) -> Choice | None:
    """Choose a work from the candidates, or return None when no work is allowed at all."""
    rng = rng or random.Random()
    works = list(works)
    pool = candidates(
        works,
        settings,
        today=today,
        season=season,
        forecast=forecast,
        history=history,
        exclude=exclude,
        country=country,
    )
    if pool is None:
        return None
    chosen = rng.choices(pool.works, weights=pool.weights, k=1)[0]
    reasons = list(pool.reasons)
    if chosen.id in palette_matches(works, settings.palette):
        reasons.append(f"{Palette(settings.palette).value} palette")
    if settings.weather_mode and forecast and chosen.weather & set(forecast):
        reasons.append("matches the forecast: " + ", ".join(sorted(chosen.weather & set(forecast))))
    return Choice(id=chosen.id, reason="; ".join(reasons) or "any", pool_size=len(pool.works))
