"""Restore a persisted market snapshot for offline diagnostics."""
from __future__ import annotations

from pa_agent.data.base import KlineBar, KlineFrame
from pa_agent.data.snapshot import compute_indicators
from pa_agent.util.timefmt import now_local_ms


def frame_from_record_klines(
    kline_data: list[dict],
    *,
    symbol: str,
    timeframe: str,
    snapshot_ts_local_ms: int | None = None,
) -> KlineFrame:
    """Build a chart/analysis frame from persisted ``kline_data`` (newest-first)."""
    rebased: list[KlineBar] = []
    for i, b in enumerate(kline_data):
        ts = float(b["ts_open"])
        if ts > 1e12:
            ts = ts / 1000.0
        rebased.append(
            KlineBar(
                seq=int(b.get("seq", i + 1)),
                ts_open=ts,
                open=float(b["open"]),
                high=float(b["high"]),
                low=float(b["low"]),
                close=float(b["close"]),
                volume=float(b.get("volume", 0)),
                closed=bool(b.get("closed", True)),
            )
        )
    if not rebased:
        raise ValueError("Record has no kline_data")
    return KlineFrame(
        symbol=symbol,
        timeframe=timeframe,
        bars=tuple(rebased),
        indicators=compute_indicators(rebased),
        snapshot_ts_local_ms=snapshot_ts_local_ms or now_local_ms(),
    )
