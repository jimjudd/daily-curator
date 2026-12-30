# ABOUTME: Tests for turning a forecast entry into weather types.
# ABOUTME: They cover the mapping from conditions and temperatures to weather types.
import pytest

from curator.forecast import weather_types


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        ({"condition": "sunny", "temperature": 18, "templow": 9, "wind_speed": 20}, {"sunny"}),
        ({"condition": "sunny", "temperature": 28, "templow": 15, "wind_speed": 5}, {"sunny", "hot", "calm"}),
        ({"condition": "cloudy", "temperature": 2, "templow": -4, "wind_speed": 8}, {"freezing", "calm"}),
        ({"condition": "rainy", "temperature": 10, "templow": 6, "wind_speed": 5}, {"rain"}),
        (
            {"condition": "lightning-rainy", "temperature": 22, "templow": 15, "wind_speed": 45},
            {"storm", "rain", "wind"},
        ),
        ({"condition": "snowy", "temperature": 0, "templow": -2}, {"snow", "freezing"}),
        ({"condition": "fog"}, {"fog"}),
        ({"condition": "windy-variant", "wind_speed": 5}, {"wind"}),
    ],
)
def test_weather_types(day, expected):
    assert weather_types(day) == expected


def test_units():
    day = {"condition": "cloudy", "temperature": 86, "templow": 70, "wind_speed": 12}
    assert weather_types(day, temperature_unit="°F", wind_speed_unit="m/s") == {"hot", "wind"}


def test_thresholds():
    day = {"condition": "cloudy", "temperature": 22, "templow": 2}
    assert weather_types(day, freezing_c=3, hot_c=20) == {"freezing", "hot"}
