# ABOUTME: Tests for the Open-Meteo forecast client.
# ABOUTME: They cover turning a daily forecast into weather types per date and the error cases.
import datetime as dt

import pytest

from curator.weather import WeatherError, condition_for, fetch_forecast, parse_daily

PAYLOAD = {
    "daily": {
        "time": ["2027-01-15", "2027-01-16"],
        "weather_code": [73, 0],
        "temperature_2m_max": [-1.0, 12.5],
        "temperature_2m_min": [-6.0, 3.0],
        "wind_speed_10m_max": [8.0, 45.0],
    }
}


@pytest.mark.parametrize(
    ("code", "condition"),
    [
        (0, "sunny"),
        (3, "cloudy"),
        (45, "fog"),
        (65, "pouring"),
        (75, "snowy"),
        (95, "lightning-rainy"),
        (None, None),
        (999, None),
    ],
)
def test_condition_for(code, condition):
    assert condition_for(code) == condition


def test_parse_daily_turns_each_day_into_weather_types():
    days = parse_daily(PAYLOAD)
    assert days[dt.date(2027, 1, 15)] == {"snow", "freezing"}
    assert days[dt.date(2027, 1, 16)] == {"sunny", "wind"}


def test_parse_daily_uses_the_given_thresholds():
    days = parse_daily(PAYLOAD, hot_c=10.0)
    assert "hot" in days[dt.date(2027, 1, 16)]


@pytest.mark.parametrize("payload", [{}, {"daily": {"time": ["2027-01-15"]}}, {"daily": None}])
def test_parse_daily_rejects_incomplete_payloads(payload):
    with pytest.raises(WeatherError):
        parse_daily(payload)


@pytest.mark.network
async def test_fetch_forecast_from_open_meteo():
    days = await fetch_forecast(52.37, 4.90)
    assert len(days) == 3
    assert all(isinstance(day, dt.date) and isinstance(types, frozenset) for day, types in days.items())
