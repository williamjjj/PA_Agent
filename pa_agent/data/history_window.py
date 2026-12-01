"""Resolve the requested analysis window against a real source response."""
from __future__ import annotations

from pa_agent.data.bar_close_wait import has_forming_bar_at_head


def history_window(bars, requested: int, symbol: str, timeframe: str, *,
                   allow_reduce: bool = True, now_ms: int | None = None) -> dict:
    forming = has_forming_bar_at_head(
        bars, timeframe, symbol=symbol, now_ms=now_ms
    )
    available = max(0, len(bars) - int(forming))
    actual = min(requested, available) if allow_reduce else requested
    return {
        "requested_bars": requested,
        "available_closed_bars": available,
        "actual_bars": actual,
        "limited": actual < requested,
    }
