# ABOUTME: Turns one daily forecast entry into weather types such as rain, snow, freezing or hot.
# ABOUTME: Pure Python with no framework imports, so it can be tested on its own.
"""Turning a weather forecast into weather types.

No Home Assistant imports, so it can be tested on its own.
"""

from __future__ import annotations

from collections.abc import Mapping

WIND_STRONG_KMH = 39.0  # Beaufort 6, a strong breeze
WIND_CALM_KMH = 11.0  # Beaufort 2 or less

CONDITIONS: dict[str, frozenset[str]] = {
    "sunny": frozenset({"sunny"}),
    "clear-night": frozenset({"clear_night"}),
    "rainy": frozenset({"rain"}),
    "pouring": frozenset({"rain"}),
    "snowy": frozenset({"snow"}),
    "snowy-rainy": frozenset({"snow", "rain"}),
    "hail": frozenset({"storm"}),
    "lightning": frozenset({"storm"}),
    "lightning-rainy": frozenset({"storm", "rain"}),
    "fog": frozenset({"fog"}),
    "windy": frozenset({"wind"}),
    "windy-variant": frozenset({"wind"}),
    "exceptional": frozenset({"storm"}),
}

WET = frozenset({"rain", "snow", "storm"})

TO_KMH = {"km/h": 1.0, "m/s": 3.6, "mph": 1.609344, "kn": 1.852, "ft/s": 1.09728}


def to_celsius(value: float, unit: str | None) -> float:
    return (value - 32) * 5 / 9 if unit in ("°F", "F") else value


def weather_types(
    day: Mapping,
    *,
    temperature_unit: str | None = "°C",
    wind_speed_unit: str | None = "km/h",
    freezing_c: float = 0.0,
    hot_c: float = 25.0,
) -> frozenset[str]:
    """Return the weather types for one daily forecast entry."""
    types = set(CONDITIONS.get(day.get("condition") or "", frozenset()))

    wind = day.get("wind_speed")
    if wind is not None:
        kmh = float(wind) * TO_KMH.get(wind_speed_unit or "km/h", 1.0)
        if kmh >= WIND_STRONG_KMH:
            types.add("wind")
        elif kmh <= WIND_CALM_KMH and not types & WET and "wind" not in types:
            types.add("calm")

    low = day.get("templow")
    high = day.get("temperature")
    coldest = low if low is not None else high
    if coldest is not None and to_celsius(float(coldest), temperature_unit) <= freezing_c:
        types.add("freezing")
    if high is not None and to_celsius(float(high), temperature_unit) >= hot_c:
        types.add("hot")
    return frozenset(types)
