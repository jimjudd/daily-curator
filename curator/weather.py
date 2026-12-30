# ABOUTME: Fetches a three-day forecast from Open-Meteo (no API key) and turns each day into weather types.
# ABOUTME: A failed or malformed response raises WeatherError so callers can drop the weather rule for the day.
from __future__ import annotations

import datetime as dt

import httpx

from curator.forecast import weather_types

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = 15.0


class WeatherError(Exception):
    """The forecast could not be fetched or understood."""


# WMO weather codes, as Open-Meteo reports them, to the condition names forecast.CONDITIONS knows.
# Codes 1 to 3 (mainly clear to overcast) say little about the picture; 0 and 1 count as sunny.
WMO_CONDITIONS: dict[int, str] = {
    0: "sunny",
    1: "sunny",
    2: "partlycloudy",
    3: "cloudy",
    45: "fog",
    48: "fog",
    51: "rainy",
    53: "rainy",
    55: "rainy",
    56: "rainy",
    57: "rainy",
    61: "rainy",
    63: "rainy",
    65: "pouring",
    66: "rainy",
    67: "pouring",
    71: "snowy",
    73: "snowy",
    75: "snowy",
    77: "snowy",
    80: "rainy",
    81: "rainy",
    82: "pouring",
    85: "snowy",
    86: "snowy",
    95: "lightning-rainy",
    96: "lightning-rainy",
    99: "lightning-rainy",
}


def condition_for(code: int | None) -> str | None:
    return WMO_CONDITIONS.get(code) if code is not None else None


def parse_daily(
    payload: dict, *, freezing_c: float = 0.0, hot_c: float = 25.0
) -> dict[dt.date, frozenset[str]]:
    """Turn an Open-Meteo response into the weather types of each forecast day."""
    try:
        daily = payload["daily"]
        days = daily["time"]
        codes = daily["weather_code"]
        highs = daily["temperature_2m_max"]
        lows = daily["temperature_2m_min"]
        winds = daily["wind_speed_10m_max"]
        return {
            dt.date.fromisoformat(day): weather_types(
                {
                    "condition": condition_for(codes[i]),
                    "temperature": highs[i],
                    "templow": lows[i],
                    "wind_speed": winds[i],
                },
                freezing_c=freezing_c,
                hot_c=hot_c,
            )
            for i, day in enumerate(days)
        }
    except (KeyError, TypeError, IndexError, ValueError) as err:
        raise WeatherError(f"Unexpected forecast from Open-Meteo: {err!r}") from err


async def fetch_forecast(
    latitude: float, longitude: float, *, freezing_c: float = 0.0, hot_c: float = 25.0
) -> dict[dt.date, frozenset[str]]:
    """The weather types for today and the next two days at a location, dated in its own time zone."""
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,wind_speed_10m_max",
        "wind_speed_unit": "kmh",
        "timezone": "auto",
        "forecast_days": 3,
    }
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as http:
            response = await http.get(OPEN_METEO_URL, params=params)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as err:
        raise WeatherError(f"Open-Meteo request failed: {err}") from err
    return parse_daily(payload, freezing_c=freezing_c, hot_c=hot_c)
