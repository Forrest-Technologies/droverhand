"""Validate extension theme colors and touch targets before exposing files to a space."""

import json
import math
import re
from itertools import combinations
from typing import Any


def _linear(value: int) -> float:
    c = value / 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _rgb(code: str) -> tuple[float, float, float]:
    if not re.fullmatch("#[0-9a-fA-F]{6}", code):
        raise ValueError
    return _linear(int(code[1:3], 16)), _linear(int(code[3:5], 16)), _linear(int(code[5:], 16))


def _hue(r: float, g: float, b: float) -> float:
    x = math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    y = math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    z = math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    return math.degrees(
        math.atan2(
            0.0259040371 * x + 0.7827717662 * y - 0.808675766 * z,
            1.9779984951 * x - 2.428592205 * y + 0.4505937099 * z,
        )
    )


def check_theme(theme: dict[str, Any]) -> None:
    raw = json.dumps(theme, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(raw.encode()) > 32 * 1024 or re.search(
        r'"[^"]*(?:gradient|shadow)[^"]*":', raw, re.IGNORECASE
    ):
        raise ValueError
    if (
        theme["format"] != 1
        or not re.fullmatch("[a-z]+(?:-[a-z]+)*", theme["id"])
        or len(theme["id"]) > 40
    ):
        raise ValueError
    if not all(isinstance(theme[k], str) and theme[k].strip() for k in ("name", "intent")):
        raise ValueError
    for part in ("row", "control"):
        sizes = theme["density"][part]
        if sizes["pointer"] < 32 or sizes["touch"] < 44:
            raise ValueError
    for mode in ("dark", "light"):
        colors = theme[mode]["color"]
        if not isinstance(colors, dict):
            raise TypeError
        light = {}
        for name, code in colors.items():
            r, g, b = _rgb(code)
            light[name] = 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05

        def contrast(a: str, b: str, minimum: float = 4.5, light: dict[str, float] = light) -> None:
            ratio = light[a] / light[b]
            if max(ratio, 1 / ratio) < minimum:
                raise ValueError

        contrast("on-accent", "ember")
        for i in range(4):
            for foreground in (
                "text",
                "text-2",
                "text-3",
                "ember",
                "ion",
                "violet",
                "ok",
                "warn",
                "danger",
                *(f"hue-{j}" for j in range(12)),
            ):
                contrast(foreground, f"bg-{i}")
        for i in range(12):
            for visor in ("visor", "visor-lit", "visor-failed"):
                contrast(visor, f"head-{i}", 3)
        for first, second in combinations(("ember", "ion", "violet"), 2):
            distance = abs(_hue(*_rgb(colors[first])) - _hue(*_rgb(colors[second])))
            if min(distance, 360 - distance) < 45:
                raise ValueError
