"""Regressions for full historical windows and Yahoo's observed DNS failure."""
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from pa_agent.data.base import DataSourceTransientError
from pa_agent.data.yfinance_source import YFinanceSource, _daily_head_closed, _resample_4h


def history_rows(count, frequency="D"):
    index = pd.date_range("2010-01-01", periods=count, freq=frequency, tz="UTC", name="Datetime")
    return pd.DataFrame({"Open": 10.0, "High": 12.0, "Low": 9.0,
                         "Close": 11.0, "Volume": 100.0}, index=index)


@pytest.mark.parametrize("timeframe,period", [("1d", "13y"), ("1h", "730d"), ("5m", "60d")])
def test_full_window_requests_enough_history(monkeypatch, timeframe, period):
    calls = []

    def history(**kwargs):
        calls.append(kwargs)
        # The old daily 2y/hourly 60d windows cannot supply the requested count.
        available = 3055 if kwargs["period"] == period else 500
        return history_rows(available, "h" if timeframe != "1d" else "D")

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(
        Ticker=lambda *_args, **_kwargs: SimpleNamespace(history=history)))
    source = YFinanceSource()
    source.connect()
    source.subscribe("QQQ", timeframe)
    bars = source.latest_snapshot(3055)
    assert len(bars) == 3055
    assert calls[0]["period"] == period
    assert calls[0]["timeout"] == 10
    assert bars[0].ts_open > bars[-1].ts_open


def test_short_minute_history_retains_actual_rows_and_caches(monkeypatch):
    calls = []

    def history(**_kwargs):
        calls.append(1)
        return history_rows(700, "30min")

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(
        Ticker=lambda *_args, **_kwargs: SimpleNamespace(history=history)))
    source = YFinanceSource()
    source.connect()
    source.subscribe("QQQ", "30m")
    bars = source.latest_snapshot(3055)
    assert len(bars) == 700
    assert len({bar.ts_open for bar in bars}) == 700
    assert source.latest_snapshot(3055) == bars
    assert len(calls) == 1


def test_four_hour_history_aggregates_ohlcv():
    frame = history_rows(8, "h")
    frame["Open"] = list(range(10, 18))
    frame["High"] = list(range(12, 20))
    frame["Low"] = list(range(9, 17))
    frame["Close"] = list(range(11, 19))
    result = _resample_4h(frame)
    assert len(result) == 2
    assert result.iloc[0].to_dict() == {"Open": 10, "High": 15, "Low": 9, "Close": 14, "Volume": 400.0}


def test_curl_dns_retries_once_with_supported_requests_session(monkeypatch):
    class DNSError(Exception):
        pass

    sessions = []

    def ticker(_symbol, session=None):
        sessions.append(session)

        def history(**_kwargs):
            if session is None:
                raise DNSError("resolver failed")
            return history_rows(120)

        return SimpleNamespace(history=history)

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(Ticker=ticker))
    source = YFinanceSource()
    source.connect()
    source.subscribe("GC=F", "1d")
    assert len(source.latest_snapshot(100)) == 100
    assert sessions[0] is None
    assert sessions[1] is source._http_session
    # Keep the working backend rather than repeating the failed resolver after
    # the short snapshot cache expires.
    source._cache_expires_at = 0
    assert len(source.latest_snapshot(100)) == 100
    assert len(sessions) == 3 and sessions[2] is sessions[1]
    source.disconnect()
    assert source._http_session is None


def test_non_dns_errors_do_not_change_http_backend(monkeypatch):
    calls = []

    def ticker(*_args, **_kwargs):
        calls.append(1)

        def history(**_kwargs):
            raise ValueError("upstream rejected interval")

        return SimpleNamespace(history=history)

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(Ticker=ticker))
    source = YFinanceSource()
    source.connect()
    source.subscribe("GC=F", "1h")
    with pytest.raises(DataSourceTransientError, match="upstream rejected interval"):
        source.latest_snapshot(100)
    assert len(calls) == 1 and source._http_session is None


def test_daily_bar_uses_exchange_close_before_midnight():
    metadata = {"exchangeTimezoneName": "America/New_York", "currentTradingPeriod": {
        "regular": {"start": pd.Timestamp("2026-12-01 09:30", tz="America/New_York"),
                    "end": pd.Timestamp("2026-12-01 16:00", tz="America/New_York")}}}
    bar = pd.Timestamp("2026-12-01 00:00", tz="America/New_York").timestamp() * 1000
    assert not _daily_head_closed(bar, metadata, pd.Timestamp("2026-12-01 15:00", tz="America/New_York").timestamp())
    assert _daily_head_closed(bar, metadata, pd.Timestamp("2026-12-01 18:00", tz="America/New_York").timestamp())


def test_overnight_future_daily_bar_waits_for_reported_session_end():
    metadata = {"exchangeTimezoneName": "America/New_York", "currentTradingPeriod": {
        "regular": {"start": pd.Timestamp("2026-12-01 18:00", tz="America/New_York"),
                    "end": pd.Timestamp("2026-12-02 17:00", tz="America/New_York")}}}
    bar = pd.Timestamp("2026-12-02 00:00", tz="America/New_York").timestamp() * 1000
    assert not _daily_head_closed(bar, metadata, pd.Timestamp("2026-12-02 16:30", tz="America/New_York").timestamp())
    assert _daily_head_closed(bar, metadata, pd.Timestamp("2026-12-02 17:01", tz="America/New_York").timestamp())


def test_snapshot_cache_reuses_history_but_expires_at_close(monkeypatch):
    import pa_agent.data.yfinance_source as module

    calls = []
    frame = history_rows(120, "5min")
    closing = frame.index[-1].timestamp() + 300
    clock = {"wall": closing - 2, "monotonic": 100.0}
    monkeypatch.setattr(module.time, "time", lambda: clock["wall"])
    monkeypatch.setattr(module.time, "monotonic", lambda: clock["monotonic"])

    def history(**_kwargs):
        calls.append(1)
        return frame

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(
        Ticker=lambda *_args, **_kwargs: SimpleNamespace(history=history)))
    source = YFinanceSource()
    source.connect()
    source.subscribe("QQQ", "5m")
    assert len(source.latest_snapshot(100)) == 100
    clock.update(wall=closing - 1, monotonic=101.0)
    assert len(source.latest_snapshot(90)) == 90
    assert len(calls) == 1
    clock.update(wall=closing + 1, monotonic=103.0)
    assert len(source.latest_snapshot(100)) == 100
    assert len(calls) == 2
    source.subscribe("SPY", "5m")
    source.latest_snapshot(100)
    assert len(calls) == 3
    source.disconnect()
    assert source._cache == []
