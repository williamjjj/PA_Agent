"""Semantic native palettes shared by widgets and pyqtgraph graphics."""
from __future__ import annotations

import re

from PyQt6.QtGui import QColor

DARK = {
    "canvas": "#101318", "panel": "#181d26", "raised": "#202733",
    "surface": "#2a3443", "border": "#303a49", "text": "#e6edf5",
    "muted": "#9caabd", "disabled": "#7f8b9d", "accent": "#f4b45f",
    "on_accent": "#080b10", "up": "#26c49a", "down": "#ef6172",
    "blue": "#79b7f4", "grid": "#657286", "axis": "#242c38",
    "selected": "#3c3022", "selected_border": "#756044",
    "green_bg": "#14372f", "green_border": "#2d6658",
    "red_bg": "#38232d", "red_border": "#77404e",
    "blue_bg": "#1f3047", "blue_border": "#3e5c80",
}
LIGHT = {
    "canvas": "#ffffff", "panel": "#f4f6f8", "raised": "#e9edf2",
    "surface": "#dde3ea", "border": "#c6cfda", "text": "#202833",
    "muted": "#526277", "disabled": "#6a788a", "accent": "#965515",
    "on_accent": "#ffffff", "up": "#087f63", "down": "#c1364a",
    "blue": "#2466ab", "grid": "#526277", "axis": "#c6cfda",
    "selected": "#fff0dc", "selected_border": "#c98b41",
    "green_bg": "#e3f4ed", "green_border": "#6fac96",
    "red_bg": "#fce8ec", "red_border": "#d3939e",
    "blue_bg": "#e7f0fb", "blue_border": "#8aaed3",
}

_resolved_mode = "dark"
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}\b")
_LIGHT_COLORS = {value: LIGHT[key] for key, value in DARK.items()}
_LIGHT_COLORS.update({
    "#252e3a": LIGHT["axis"], "#536278": "#8898ac", "#62748c": "#718297",
    "#71839a": "#718297", "#ffcb89": "#a66320", "#daa052": "#7f4610",
    "#4f402e": "#f4d6af", "#934451": "#c1364a", "#3c2530": "#fce8ec",
    "#76b5fa": "#2466ab", "#b6a0ed": "#7253b1", "#d6cb8c": "#756317",
    "#85cfd5": "#24777f", "#dba2bd": "#9b4c74", "#d49cda": "#92509a",
    "#00d084": "#087f63", "#ff4757": "#c1364a", "#ffc800": "#965515",
    "#ffd700": "#965515", "#1e90ff": "#2466ab", "#00c850": "#087f63",
    "#64dc8c": "#3d8455", "#dc3232": "#c1364a", "#465163": "#9aa7b8",
    "#f6ca8f": "#b3742b", "#b4b4b4": "#617086",
    "#8b949e": "#526277", "#6e7681": "#627185", "#c9d1d9": "#202833",
    "#e6edf3": "#202833", "#161b22": "#f4f6f8", "#21262d": "#e9edf2",
    "#1c2128": "#e9edf2", "#30363d": "#c6cfda", "#484f58": "#8898ac",
    "#465267": "#8a99ab", "#e6b800": "#906417", "#ffcf33": "#906417",
    "#f85149": "#c1364a", "#3fb950": "#087f63", "#58a6ff": "#2466ab",
    "#79c0ff": "#2466ab", "#a371f7": "#7253b1", "#86efac": "#087f63",
    "#fca5a5": "#c1364a", "#fde047": "#906417",
})


def palette(mode: str | None = None) -> dict[str, str]:
    return LIGHT if (mode or _resolved_mode) == "light" else DARK


def set_resolved_mode(mode: str) -> None:
    global _resolved_mode
    _resolved_mode = mode


def semantic_color(color: str, mode: str | None = None) -> str:
    """Adjust luminance while preserving each series' established color role."""
    if (mode or _resolved_mode) == "light":
        return _LIGHT_COLORS.get(color.lower(), color)
    return color


def themed_stylesheet(source: str, mode: str | None = None) -> str:
    return _HEX_COLOR.sub(lambda match: semantic_color(match.group(), mode), source)


def apply_plot_palette(plot, grid: dict | None = None) -> None:
    """Axes supply grid rendering; no per-tick graphics items are allocated."""
    colors = palette()
    settings = grid or {}
    plot.setBackground(colors["canvas"])
    opacity = float(settings.get("opacity", .22))
    grid_color = settings.get("color") or colors["grid"]
    for name, enabled in (("bottom", settings.get("vertical", True)),
                          ("left", settings.get("horizontal", True))):
        axis = plot.getAxis(name)
        axis.setTextPen(colors["muted"])
        axis.setPen(colors["axis"])
        axis.setTickPen(grid_color)
        axis.setGrid(int(round(opacity * 255)) if enabled and opacity > 0 else False)
    # Main/upper subplots hide their bottom timestamps. A zero-height top axis
    # keeps the vertical coordinate grid available in every linked subplot.
    top = plot.getAxis("top")
    top.setHeight(0)
    top.setStyle(showValues=False, tickLength=0)
    top.setPen(colors["axis"])
    top.setTickPen(grid_color)
    top.setGrid(int(round(opacity * 255)) if settings.get("vertical", True) and opacity > 0 else False)
    plot.showAxis("top", True)
    plot.getAxis("bottom").setGrid(False)


def normalize_grid(value: dict | None = None) -> dict:
    value = value if isinstance(value, dict) else {}
    color = value.get("color") or ""
    if color and not QColor(color).isValid():
        color = ""
    try:
        opacity = max(0., min(1., float(value.get("opacity", .22))))
    except (ValueError, TypeError):
        opacity = .22
    return {"horizontal": bool(value.get("horizontal", True)),
            "vertical": bool(value.get("vertical", True)), "color": color, "opacity": opacity}
