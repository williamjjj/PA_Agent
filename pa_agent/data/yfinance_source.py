"""yfinance-based data source for futures and equity data.

Supports symbols like GC=F (Gold), CL=F (Crude Oil), ES=F (S&P 500),
NQ=F (Nasdaq), BTC-USD, etc.

Yahoo limits minute history to 8/60 days and hourly history to 730 days.
Longer daily histories are requested according to the required bar count.
"""
from __future__ import annotations

import logging
import math
import time

from pa_agent.data.base import (
    DataSource,
    DataSourceTransientError,
    KlineBar,
    normalize_kline_bar,
)
from pa_agent.data.datetime_ts import datetime_to_ts_ms
from pa_agent.data.refresh_policy import snapshot_cache_ttl_s

logger = logging.getLogger(__name__)

# Map our timeframe strings → yfinance interval strings
_TF_MAP: dict[str, str] = {
    "1m":  "1m",
    "2m":  "2m",
    "5m":  "5m",
    "15m": "15m",
    "30m": "30m",
    "1h":  "1h",
    "4h":  "1h",   # yfinance has no 4h; aggregate hourly OHLCV
    "1d":  "1d",
    "1w":  "1wk",
    "1M":  "1mo",
}

# How many bars to request from yfinance (we need more for 4h aggregation)
_FETCH_MULTIPLIER: dict[str, int] = {
    "4h": 4,   # fetch 4x bars then downsample
}

def _history_period(timeframe: str, count: int) -> str:
    """Cover trading sessions without exceeding Yahoo's intraday retention."""
    if timeframe == "1m":
        return "8d"
    if timeframe in {"2m", "5m", "15m", "30m"}:
        return "60d"
    if timeframe in {"1h", "4h"}:
        # Allow six hourly bars per equity session and 240 sessions per year.
        # Futures trade longer sessions, so the same window also covers them.
        hourly_count = count * _FETCH_MULTIPLIER.get(timeframe, 1) + 10
        days = min(730, max(60, math.ceil(hourly_count / 6 * 365 / 240)))
        return f"{days}d"
    bars_per_year = {"1d": 240, "1w": 50, "1M": 12}[timeframe]
    years = max(2, math.ceil((count + 10) / bars_per_year))
    return "max" if years > 99 else f"{years}y"


class YFinanceSource(DataSource):
    """K-line data from Yahoo Finance (yfinance).

    Suitable for futures (GC=F, CL=F, ES=F, NQ=F) and crypto (BTC-USD).
    Short histories retain their actual length for the caller's depth display.
    """

    def __init__(self) -> None:
        self._symbol: str = ""
        self._timeframe: str = ""
        self._connected: bool = False
        self._http_session = None
        self._history_metadata: dict = {}
        self._cache: list[KlineBar] = []
        self._cache_expires_at = 0.0
        self._cache_requested_n = 0

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def connect(self) -> None:
        try:
            import yfinance  # noqa: F401  — just verify it's installed
            self._connected = True
            logger.info("YFinanceSource connected (yfinance available)")
        except ImportError as exc:
            raise DataSourceTransientError(
                "yfinance not installed — run: pip install yfinance"
            ) from exc

    def disconnect(self) -> None:
        self._connected = False
        if self._http_session is not None:
            self._http_session.close()
            self._http_session = None
        self._history_metadata = {}
        self._cache = []
        self._cache_expires_at = 0.0
        self._cache_requested_n = 0
        logger.info("YFinanceSource disconnected")

    # ── Discovery ─────────────────────────────────────────────────────────────

    def list_symbols(self) -> list[str]:
        return [
            "GC=F",    # Gold futures
            "CL=F",    # Crude Oil futures
            "ES=F",    # S&P 500 futures
            "NQ=F",    # Nasdaq futures
            "SI=F",    # Silver futures
            "HG=F",    # Copper futures
            "BTC-USD", # Bitcoin
            "ETH-USD", # Ethereum
        ]

    def supported_timeframes(self) -> list[str]:
        return list(_TF_MAP.keys())

    # ── Subscription ──────────────────────────────────────────────────────────

    def subscribe(self, symbol: str, timeframe: str) -> None:
        if timeframe not in _TF_MAP:
            raise ValueError(
                f"Unsupported timeframe: {timeframe!r}. Use one of {list(_TF_MAP)}"
            )
        self._symbol = symbol
        self._timeframe = timeframe
        self._cache = []
        self._cache_expires_at = 0.0
        self._cache_requested_n = 0
        logger.info("YFinanceSource subscribed: %s %s", symbol, timeframe)

    def unsubscribe(self) -> None:
        self._symbol = ""
        self._timeframe = ""
        self._cache = []
        self._cache_expires_at = 0.0
        self._cache_requested_n = 0
        logger.info("YFinanceSource unsubscribed")

    # ── Data fetch ────────────────────────────────────────────────────────────

    def latest_snapshot(self, n: int) -> list[KlineBar]:
        """Return up to *n* real bars newest-first; never pad missing history."""
        if not self._connected:
            raise DataSourceTransientError("Not connected — call connect() first")
        if not self._symbol or not self._timeframe:
            raise DataSourceTransientError("Not subscribed — call subscribe() first")
        if self._cache and n <= self._cache_requested_n and time.monotonic() < self._cache_expires_at:
            return self._cache[:n]

        try:
            import yfinance as yf
        except ImportError as exc:
            raise DataSourceTransientError("yfinance not installed") from exc

        yf_interval = _TF_MAP[self._timeframe]
        is_4h = self._timeframe == "4h"

        period = _history_period(self._timeframe, n)
        requested_at = time.time()

        try:
            df = self._history(yf, period, yf_interval)
        except Exception as exc:
            raise DataSourceTransientError(f"yfinance fetch failed: {exc}") from exc

        if df is None or df.empty:
            raise DataSourceTransientError(
                f"yfinance returned no data for {self._symbol} {yf_interval}"
            )

        # For 4h: resample 1h → 4h
        if is_4h:
            df = _resample_4h(df)
            if df.empty:
                raise DataSourceTransientError(f"yfinance returned no valid 4h data for {self._symbol}")

        # Keep the requested window, or all available rows when history is short.
        df = df.tail(n)
        latest_time = df.index[-1]

        # Reverse to newest-first
        df = df.iloc[::-1].reset_index()

        bars: list[KlineBar] = []
        for i, row in enumerate(df.itertuples(index=False)):
            ts_ms = _row_ts_ms(row)
            head_closed = i == 0 and self._timeframe == "1d" and _daily_head_closed(
                ts_ms, self._history_metadata, time.time()
            )
            # bars[0] is the forming (most recent, possibly unclosed) bar
            bars.append(
                normalize_kline_bar(
                    KlineBar(
                        seq=i + 1,
                        ts_open=ts_ms,
                        open=float(row.Open),
                        high=float(row.High),
                        low=float(row.Low),
                        close=float(row.Close),
                        volume=float(getattr(row, "Volume", 0.0)),
                        closed=(i != 0 or head_closed),
                    )
                )
            )
            if len(bars) >= n:
                break

        self._cache_snapshot(bars, latest_time, requested_at, n)
        return bars

    def _cache_snapshot(self, bars, latest_time, requested_at, requested_n):
        import pandas as pd

        from pa_agent.data.bar_close_wait import timeframe_to_seconds

        ttl = snapshot_cache_ttl_s(self._timeframe)
        closing_at = None
        if not bars[0].closed:
            if self._timeframe == "1d":
                regular = self._history_metadata.get("currentTradingPeriod", {}).get("regular", {})
                end = regular.get("end")
                if end is not None:
                    closing_at = end.timestamp() if hasattr(end, "timestamp") else float(end)
            elif self._timeframe == "1M":
                closing_at = (latest_time + pd.DateOffset(months=1)).timestamp()
            else:
                duration = timeframe_to_seconds(self._timeframe)
                if duration:
                    closing_at = latest_time.timestamp() + duration
            # A request that straddles the close must be refetched too: its
            # response may contain a pre-close candle captured by the upstream.
            if closing_at is not None and closing_at > requested_at:
                ttl = min(ttl, max(0.0, closing_at - time.time()))
        self._cache = bars
        self._cache_expires_at = time.monotonic() + ttl
        self._cache_requested_n = requested_n

    def _history(self, yf, period: str, interval: str):
        kwargs = {"period": period, "interval": interval, "timeout": 10, "raise_errors": True}
        try:
            ticker = yf.Ticker(self._symbol, session=self._http_session)
            frame = ticker.history(**kwargs)
        except Exception as exc:
            # curl's resolver can fail while Windows DNS succeeds. yfinance
            # supports requests.Session as an alternative HTTP backend; retry
            # only this concrete DNS failure, once, using the system resolver.
            if self._http_session is not None or type(exc).__name__ != "DNSError":
                raise
            import requests

            self._http_session = requests.Session()
            self._http_session.headers["User-Agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
            logger.info("Yahoo curl DNS failed; retrying through the system HTTP resolver")
            ticker = yf.Ticker(self._symbol, session=self._http_session)
            frame = ticker.history(**kwargs)
        # get_history_metadata reuses this response. Only tradingPeriods is lazy;
        # currentTradingPeriod and exchangeTimezoneName do not trigger a request.
        metadata = getattr(ticker, "get_history_metadata", None)
        self._history_metadata = metadata() if callable(metadata) else {}
        return frame


# ── Helpers ───────────────────────────────────────────────────────────────────


def _daily_head_closed(ts_ms: int, metadata: dict, now_seconds: float) -> bool:
    """Use the reported exchange session, including overnight futures sessions."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    regular = metadata.get("currentTradingPeriod", {}).get("regular", {})
    if not regular or not metadata.get("exchangeTimezoneName"):
        return False
    try:
        zone = ZoneInfo(metadata["exchangeTimezoneName"])

        def seconds(value):
            return value.timestamp() if hasattr(value, "timestamp") else float(value)

        start, end = seconds(regular["start"]), seconds(regular["end"])
        bar_date = datetime.fromtimestamp(ts_ms / 1000, zone).date()
        start_date = datetime.fromtimestamp(start, zone).date()
        end_date = datetime.fromtimestamp(end, zone).date()
        if bar_date < start_date:
            return True
        return start_date <= bar_date <= end_date and now_seconds >= end
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _resample_4h(df):
    """Resample a 1h OHLCV DataFrame to 4h bars."""
    import pandas as pd

    df = df.copy()
    # Ensure the index is a DatetimeIndex
    if not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index)

    # Make timezone-aware if needed
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")

    resampled = df.resample("4h").agg({
        "Open":   "first",
        "High":   "max",
        "Low":    "min",
        "Close":  "last",
        "Volume": "sum",
    }).dropna()
    return resampled


def _row_ts_ms(row) -> int:
    """Extract bar open time in milliseconds from a yfinance DataFrame row."""
    dt = getattr(row, "Datetime", None) or getattr(row, "Date", None)
    return datetime_to_ts_ms(dt)
