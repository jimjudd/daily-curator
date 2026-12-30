# ABOUTME: Tests for matte ids and matching a matte colour to a painting.
# ABOUTME: They cover valid ids, the fixed colours and the colour matching.
import pytest

from curator.matte import (
    MATTE_COLORS,
    MATTE_STYLES,
    matched_matte_color,
    matched_matte_colour_from_palette,
    matte_id,
)


@pytest.mark.parametrize(
    ("warmth", "expected"),
    [(0.1, "polar"), (0.29, "polar"), (0.5, "neutral"), (0.7, "warm"), (None, "neutral")],
)
def test_matched_white_follows_warmth(warmth, expected):
    assert matched_matte_color({"warmth": warmth}) == expected


def test_matched_white_without_colours():
    assert matched_matte_color(None) == "neutral"


def test_a_navy_painting_gets_a_navy_matte():
    colors = {"warmth": 0.1, "dominant": [{"hex": "#1f2c4b", "share": 0.5}]}
    assert matched_matte_colour_from_palette(colors) == "navy"


def test_no_close_colour_falls_back_to_a_white():
    assert matched_matte_colour_from_palette({"warmth": 0.1, "dominant": []}) == "polar"


@pytest.mark.parametrize(
    ("style", "color", "colors", "expected"),
    [
        ("none", "match_white", {"warmth": 0.1}, "none"),
        ("modernthin", "match_white", {"warmth": 0.1}, "modernthin_polar"),
        ("modern", "sand", None, "modern_sand"),
        ("shadowbox", "match_color", {"dominant": [{"hex": "#1f2c4b", "share": 0.5}], "warmth": 0.1}, "shadowbox_navy"),
        ("bogus", "polar", None, "none"),
        ("modern", "bogus", {"warmth": 0.9}, "modern_warm"),
    ],
)
def test_matte_id(style, color, colors, expected):
    assert matte_id(style, color, colors) == expected


def test_the_style_and_colour_lists_include_the_defaults():
    assert "none" in MATTE_STYLES
    assert "match_white" in MATTE_COLORS
