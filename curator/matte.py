# ABOUTME: Builds the TV's matte ids (such as modernthin_polar) and matches a matte colour to a painting.
# ABOUTME: Colour matching compares the painting's dominant colours with the TV's mattes in CIELAB.
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

# Mattes the TV draws around the painting. Only the styles that suit a 16:9 picture: panoramic,
# triptych, mix and squares are made for other shapes. "match_white" picks a white that suits the
# painting's warmth, "match_color" the colour closest to one of the painting's own colours.
MATTE_STYLES = ("none", "modernthin", "modern", "modernwide", "flexible", "shadowbox")
MATTE_COLORS = (
    "match_white",
    "match_color",
    "polar",
    "neutral",
    "antique",
    "warm",
    "sand",
    "black",
    "seafoam",
    "sage",
    "burgandy",
    "navy",
    "apricot",
    "byzantine",
    "lavender",
    "redorange",
    "skyblue",
    "turquoise",
)

# The TV's matte colours as a screen shows them: measured on a 2022 Frame, with the camera's colour cast
# taken out and checked by eye next to the mattes.
MATTE_HEX = {
    "polar": "#f3f2ed",
    "neutral": "#b0b1b9",
    "antique": "#dfd5d5",
    "warm": "#f0eadf",
    "sand": "#d1ae9b",
    "black": "#302d35",
    "seafoam": "#748497",
    "sage": "#9da794",
    "burgandy": "#6a2430",
    "navy": "#1f2c4b",
    "apricot": "#efb464",
    "byzantine": "#7c3e69",
    "lavender": "#dcbcdb",
    "redorange": "#d1532f",
    "skyblue": "#8db7da",
    "turquoise": "#3ea2a5",
}

# Colours that are not whites or black, for matching a painting's own colours.
_COLOURED_MATTES = (
    "sand",
    "seafoam",
    "sage",
    "burgandy",
    "navy",
    "apricot",
    "byzantine",
    "lavender",
    "redorange",
    "skyblue",
    "turquoise",
)
_MIN_SHARE = 0.08  # a colour must cover this much of the painting to be matched
_MAX_DISTANCE = 20  # and lie this close to a matte colour (CIE76 ΔE); otherwise a white is chosen
_CLOSENESS = 1.5  # how much chroma one unit of ΔE closer is worth, among the close mattes


def matte_id(style: str, color: str, colors: Mapping[str, Any] | None) -> str:
    """The TV's matte id for a work, such as ``modernthin_polar``, or ``none``."""
    style = style if style in MATTE_STYLES else "none"
    if style == "none":
        return "none"
    color = color if color in MATTE_COLORS else "match_white"
    if color == "match_white":
        color = matched_matte_color(colors)
    elif color == "match_color":
        color = matched_matte_colour_from_palette(colors)
    return f"{style}_{color}"


def matched_matte_color(colors: Mapping[str, Any] | None) -> str:
    """A matte colour that suits the painting: white for cool tones, warm for warm ones, neutral between."""
    warmth = (colors or {}).get("warmth")
    if warmth is None:
        return "neutral"
    if warmth < 0.3:
        return "polar"
    if warmth > 0.6:
        return "warm"
    return "neutral"


def matched_matte_colour_from_palette(colors: Mapping[str, Any] | None) -> str:
    """A coloured matte close to one of the painting's main colours, or a suitable white if none is close.

    Of the mattes close enough, the one that is most colourful for how close it is wins: a clear blue
    or red in a painting gets its matte rather than the muted sage or sand that are close to many
    paintings' mid-tones, and between those muted ones the closer one counts for more.
    """
    dominant = [c for c in (colors or {}).get("dominant", []) if c.get("share", 0) >= _MIN_SHARE]
    close: dict[str, float] = {}  # matte -> its smallest distance to one of the colours
    for color in dominant:
        try:
            painted = _lab(color["hex"])
        except (KeyError, ValueError):
            continue
        for matte in _COLOURED_MATTES:
            distance = math.dist(painted, _lab(MATTE_HEX[matte]))
            if distance < _MAX_DISTANCE:
                close[matte] = min(distance, close.get(matte, distance))
    if not close:
        return matched_matte_color(colors)
    return max(close, key=lambda matte: _chroma(MATTE_HEX[matte]) - _CLOSENESS * close[matte])


def _chroma(hex_color: str) -> float:
    """How colourful a colour is: its CIELAB chroma."""
    _, a, b = _lab(hex_color)
    return math.hypot(a, b)


def _lab(hex_color: str) -> tuple[float, float, float]:
    """An sRGB hex colour such as ``#a8c3b9`` in CIELAB, under D65."""
    r, g, b = (int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5))

    def linear(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = linear(r), linear(g), linear(b)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(v: float) -> float:
        return v ** (1 / 3) if v > 0.008856 else 7.787 * v + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)
